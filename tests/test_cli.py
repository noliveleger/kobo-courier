import stat
import sys

import httpx
import pytest
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
)
from rich.text import Text
from typer.testing import CliRunner

from kobo_courier import cli
from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.constants import DEFAULT_THREADS
from kobo_courier.crypto import load_private_key
from kobo_courier.exceptions import (
    ApiError,
    CourierError,
    MissingTokenError,
    PassphraseError,
)
from kobo_courier.keys import KeyStore
from kobo_courier.servers import ServerStore
from tests.encrypted_project import (
    ENKETO_SUBMISSIONS,
    KEY_PATH,
    add_encrypted_submissions,
)
from tests.fake_destination import COPY_UID, FakeDestination
from tests.fake_server import ASSET_UID, FakeKpi

runner = CliRunner()


@pytest.fixture
def server(monkeypatch):
    server = FakeKpi()
    monkeypatch.setattr(
        cli,
        'KpiClient',
        lambda url, token: KpiClient(url, token, server.transport),
    )
    return server


def test_help_shows_how_to_start():
    for arguments in ([], ['help'], ['--help'], ['-h']):
        output = _get_help(*arguments)
        assert 'Getting started' in output
        assert 'kobo-courier accounts add work --server eu' in output


def test_help_of_command():
    output = _get_help('help', 'accounts', 'add')
    assert '--kpi-url' in output
    output = _get_help('help', 'decrypt')
    assert '--refresh' in output


def test_download(server, tmp_path):
    server.versions['v1'] = {'survey': []}
    server.add_submission(
        1,
        'uuid-1',
        f'<{ASSET_UID}><name>Ada</name>'
        f'<meta><instanceID>uuid:uuid-1</instanceID></meta></{ASSET_UID}>',
    )
    arguments = ['accounts', 'add', 'work', '--kpi-url', server.url]
    result = runner.invoke(
        cli.app, [*arguments, '--openrosa-url', server.url], input='secret\ny\n'
    )
    assert result.exit_code == 0, result.output
    assert 'secret' not in result.output
    config_files = (tmp_path / 'config').iterdir()
    assert not any(
        'secret' in path.read_text(encoding='utf-8') for path in config_files
    )

    result = runner.invoke(cli.app, ['download', ASSET_UID])
    assert result.exit_code == 0, result.output
    assert '1 new submissions downloaded' in result.output
    (report_path,) = tmp_path.glob('storage/*/*/reports/*-download.txt')
    assert '1 new submissions downloaded' in report_path.read_text(encoding='utf-8')
    (path,) = tmp_path.glob('storage/*/*/submissions/uuid-1/submission.xml')
    assert 'Ada' in path.read_text(encoding='utf-8')

    assert 'Nothing to decrypt' in _invoke('decrypt', ASSET_UID)
    with pytest.raises(CourierError, match=f'kobo-courier download {ASSET_UID}'):
        _invoke('copy', ASSET_UID)
    with pytest.raises(CourierError, match='does not go with'):
        _invoke('decrypt', ASSET_UID, '--no-update', '--refresh')
    with pytest.raises(CourierError, match='use `kobo-courier copy`'):
        _invoke('upload', ASSET_UID)


def test_decrypt(server, tmp_path):
    _add_account(server, 'work')
    add_encrypted_submissions(server)
    _invoke('keys', 'add', str(KEY_PATH))
    count = len(ENKETO_SUBMISSIONS)

    output = _invoke('decrypt', ASSET_UID)
    assert f'{count} new submissions downloaded' in output
    assert f'{count} submissions decrypted' in output
    decrypted_paths = list(tmp_path.glob('storage/*/*/decrypted/*/submission.xml'))
    assert len(decrypted_paths) == count

    output = _invoke('download', ASSET_UID)
    assert f'{count} submissions already decrypted' in output
    output = _invoke('decrypt', ASSET_UID, '--no-update')
    assert 'downloaded' not in output
    assert f'{count} submissions already decrypted' in output


def test_accounts(server):
    _add_account(server, 'first')
    output = _add_account(server, 'second')
    assert 'accounts use second' in output
    assert 'first' in _invoke('accounts', 'current')

    _invoke('accounts', 'use', 'second')
    assert 'second' in _invoke('accounts', 'current')
    starred_lines = [x for x in _invoke('accounts', 'list').splitlines() if '*' in x]
    assert len(starred_lines) == 1
    assert 'second' in starred_lines[0]

    assert 'Account: second' in _invoke('projects')
    server.asset['deployment__active'] = False
    output = _invoke('projects', '--account', 'first')
    assert 'Account: first' in output
    assert 'archived' in output
    _invoke('accounts', 'remove', 'second')
    assert 'first' in _invoke('accounts', 'current')


def test_key_of_project(server, tmp_path):
    _add_account(server, 'work')
    # In the folder of the application, unless told otherwise
    _invoke('keys', 'create', 'right')
    _invoke('keys', 'create', 'wrong', '--path', str(tmp_path / 'wrong.pem'))
    right_path = tmp_path / 'config/keys/right.pem'
    if sys.platform != 'win32':
        assert stat.S_IMODE(right_path.parent.stat().st_mode) == 0o700
    arguments = ['keys', 'add', str(right_path), '--project', ASSET_UID]
    server.versions = {'v1': {'survey': []}}
    with pytest.raises(CourierError, match='not encrypted'):
        _invoke(*arguments)

    public_key = right_path.with_name('right-public.pem').read_text(encoding='utf-8')
    server.versions['v1']['settings'] = {'public_key': public_key}
    arguments[2] = str(tmp_path / 'wrong.pem')
    with pytest.raises(CourierError, match='is not the key of the project'):
        _invoke(*arguments)
    arguments[2] = str(right_path)
    assert 'added for the project Survey' in _invoke(*arguments)

    keys = {key.name: key for key in KeyStore(tmp_path / 'config').get_all()}
    assert keys['right'].projects == {f'{server.url}/{ASSET_UID}': 'Survey'}
    assert keys['wrong'].projects == {}

    # Somebody deploys the form with another key
    server.versions['v2'] = {'survey': [], 'settings': {'public_key': 'MIIB'}}
    server.asset.update(deployment__encrypted=True, deployed_version_id='v2')
    output = _invoke('projects')
    assert 'key changed' in output
    assert "The form of the project 'Survey' is now encrypted" in output
    assert f'kobo-courier keys remove right --project {ASSET_UID}' in output
    _invoke('keys', 'remove', 'right', '--project', ASSET_UID)
    assert 'key changed' not in _invoke('projects')
    with pytest.raises(CourierError, match='not used by'):
        _invoke('keys', 'remove', 'right', '--project', ASSET_UID)


def test_passphrase_is_saved_if_wanted(server, tmp_path):
    _add_account(server, 'work')
    add_encrypted_submissions(server)
    path = tmp_path / 'protected.pem'
    path.write_bytes(
        load_private_key(KEY_PATH.read_bytes()).private_bytes(
            Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(b'open sesame')
        )
    )
    _invoke('keys', 'add', str(path), input='open sesame\nn\n')

    # Not saved, so it is asked for again. It is saved this time
    output = _invoke('decrypt', ASSET_UID, input='wrong\nopen sesame\ny\n')
    assert 'The passphrase is wrong' in output
    assert 'sesame' not in output
    config_files = (tmp_path / 'config').iterdir()
    assert not any(
        'sesame' in file.read_text(encoding='utf-8') for file in config_files
    )

    output = _invoke('decrypt', ASSET_UID, '--refresh')
    assert f'{len(ENKETO_SUBMISSIONS)} submissions decrypted' in output
    assert 'Passphrase of' not in output

    (key,) = KeyStore(tmp_path / 'config').get_all()
    _invoke('keys', 'remove', key.name)
    with pytest.raises(PassphraseError):
        KeyStore(tmp_path / 'config').load(key, lambda key: 'wrong')


def test_copy_to_another_account(server, monkeypatch, tmp_path):
    destination_server = FakeDestination()
    servers = {s.url: s for s in (server, destination_server)}
    tokens = []

    def _get_client(client_class):
        def _create(url, token):
            tokens.append((url, token))
            return client_class(url, token, servers[url].transport)

        return _create

    monkeypatch.setattr(cli, 'KpiClient', _get_client(KpiClient))
    monkeypatch.setattr(cli, 'OpenRosaClient', _get_client(OpenRosaClient))
    _add_account(server, 'first')
    _add_account(destination_server, 'second')

    server.versions['v1'] = {'survey': [{'type': 'text', 'name': 'name'}]}
    server.add_submission(
        1,
        'uuid-1',
        f'<{ASSET_UID} id="{ASSET_UID}"><name>Ada</name><__version__>v1</__version__>'
        f'<meta><instanceID>uuid:uuid-1</instanceID></meta></{ASSET_UID}>',
    )
    arguments = ['copy', ASSET_UID, '--account', 'first', '--to-account', 'second']
    with pytest.raises(CourierError, match='has not been downloaded'):
        _invoke(*arguments, '--no-update')
    result = runner.invoke(cli.app, arguments, input='n\n')
    assert result.exit_code == 1
    assert '1 new submissions downloaded' in result.output
    assert 'on the account second' in result.output
    assert not destination_server.asset['has_deployment']

    output = _invoke(*arguments, '--yes')
    assert '1 submissions uploaded' in output
    assert list(destination_server.submissions) == ['uuid:uuid-1']

    # It would be another copy, unless told otherwise
    output = runner.invoke(cli.app, arguments, input='n\n').output
    assert f'already copied to {COPY_UID}' in ' '.join(output.split())
    output = _invoke(*arguments, '--target-asset-uid', COPY_UID, '--yes')
    assert 'already copied' not in output
    assert '1 submissions already there' in output
    with pytest.raises(CourierError, match='for a new project'):
        _invoke(*arguments, '--target-asset-uid', COPY_UID, '--name', 'Other')

    # Somebody translates the submission, then the account chooses to send that too
    server.advanced_features = [
        {
            'question_xpath': 'name',
            'action': 'manual_translation',
            'params': [{'language': 'en'}],
        }
    ]
    date = '2026-12-01T10:00:00Z'
    version = {
        '_data': {'language': 'en', 'source_language': 'fr', 'value': 'Ada'},
        '_dateCreated': date,
        '_dateAccepted': date,
    }
    server.supplements['uuid-1'] = {
        'name': {'manual_translation': {'en': {'_versions': [version]}}}
    }
    arguments += ['--target-asset-uid', COPY_UID, '--yes']
    assert 'use `--supplements`' in _invoke(*arguments)
    assert destination_server.supplements == {}
    arguments.append('--supplements')
    assert 'Added to 1 submissions: 1 translations' in _invoke(*arguments)
    assert not [*tmp_path.glob('storage/*/*/reports/*.csv')]

    # Another one names a version that the project does not have
    xml = f'<{ASSET_UID} id="{ASSET_UID}"><__version__>v9</__version__></{ASSET_UID}>'
    server.add_submission(2, 'uuid-2', xml)
    result = runner.invoke(cli.app, arguments)
    (path,) = tmp_path.glob('storage/*/*/reports/*-upload-errors.csv')
    assert (result.exit_code, f'Errors: {path}' in result.output) == (1, True)
    header, error = path.read_text(encoding='utf-8-sig').splitlines()
    assert header == 'rootUuid,error'
    assert error.startswith('uuid-2,') and 'the version v9' in error

    # Nothing is uploaded once the copy on this computer cannot be updated
    server.failures = [httpx.Response(503)]
    result = runner.invoke(cli.app, arguments)
    assert isinstance(result.exception, ApiError)
    assert 'use `--no-update`' in result.output
    result = runner.invoke(cli.app, [*arguments, '--no-update'])
    assert 'new submissions downloaded' not in result.output
    assert '1 submissions already there' in result.output


def test_token_is_saved_if_wanted(server, monkeypatch):
    arguments = ['accounts', 'add', 'work', '--kpi-url', server.url]
    _invoke(*arguments, '--openrosa-url', server.url, input='secret\nn\n')
    # Nobody answers
    with pytest.raises(MissingTokenError, match='KOBO_COURIER_TOKEN_WORK'):
        _invoke('projects')
    with monkeypatch.context() as context:
        context.setenv('KOBO_COURIER_TOKEN_WORK', 'secret')
        assert 'Survey' in _invoke('projects')

    output = _invoke('projects', input='wrong\nsecret\nn\n')
    assert 'did not accept the API token' in output
    assert 'Survey' in output
    assert 'secret' not in output
    _invoke('projects', input='secret\ny\n')
    assert 'API token' not in _invoke('projects')

    # Adding the account again without saving the token deletes the saved one
    _invoke(*arguments, '--openrosa-url', server.url, input='secret\nn\n')
    with pytest.raises(MissingTokenError):
        _invoke('projects')


def test_ui_uses_same_storage_as_commands(monkeypatch, tmp_path):
    directories = []
    monkeypatch.setattr(
        'kobo_courier.ui.window.open_window',
        lambda storage_dir, page_url: directories.append(storage_dir),
    )
    monkeypatch.delenv('KOBO_COURIER_STORAGE_DIR')
    monkeypatch.chdir(tmp_path)
    _invoke('ui')
    _invoke('ui', '--storage', 'elsewhere')
    assert directories == [
        tmp_path.resolve() / 'storage',
        tmp_path.resolve() / 'elsewhere',
    ]


def test_permissions(server, tmp_path):
    _add_account(server, 'work')
    server.asset |= {
        'deployment__submission_count': None,
        'owner__username': 'bob',
        'permissions': [
            {
                'user': '/api/v2/users/ada/',
                'permission': '/api/v2/permissions/view_asset/',
            }
        ],
    }
    output = _invoke('projects')
    assert 'bob' in output
    assert not any(word in output for word in ('None', 'download', 'copy', 'upload'))
    with pytest.raises(CourierError, match='not allowed to see its submissions'):
        _invoke('download', ASSET_UID)
    assert not (tmp_path / 'storage').exists()

    server.asset['permissions'][0][
        'permission'
    ] = '/api/v2/permissions/add_submissions/'
    assert 'upload' in _invoke('projects')


def test_threads_of_server(server, tmp_path):
    _add_account(server, 'work')
    server_store = ServerStore(tmp_path / 'config')
    assert server_store.get_threads(server.url) == DEFAULT_THREADS
    _invoke('servers', 'set', server.url, '--threads', '7')
    assert server_store.get_threads(server.url) == 7
    assert ' 7 ' in _invoke('servers', 'list')
    with pytest.raises(CourierError, match='No account uses'):
        _invoke('servers', 'set', 'eu', '--threads', '7')


def _add_account(server, name):
    arguments = ['accounts', 'add', name, '--kpi-url', server.url]
    result = runner.invoke(
        cli.app, [*arguments, '--openrosa-url', server.url], input='secret\ny\n'
    )
    assert result.exit_code == 0, result.output
    return result.output


def _get_help(*arguments):
    """
    Typer colors the help on GitHub, even if the output is not a terminal.
    """

    result = runner.invoke(cli.app, arguments)
    # The help is printed bit by bit: it may crash after the text that is looked for
    assert isinstance(result.exception, SystemExit | None), result.exception
    return Text.from_ansi(result.output).plain


def _invoke(*arguments, input=None):
    result = runner.invoke(cli.app, arguments, input=input)
    if isinstance(result.exception, CourierError):
        raise result.exception
    assert result.exit_code == 0, result.output
    return result.output
