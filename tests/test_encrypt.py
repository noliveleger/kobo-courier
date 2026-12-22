import stat
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import httpx
import keyring
import openpyxl
import pytest
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
)
from keyring.backends.fail import Keyring as FailKeyring
from typer.testing import CliRunner

from kobo_courier import cli
from kobo_courier.api.kpi import KpiClient
from kobo_courier.crypto import (
    generate_key_pair,
    load_private_key,
    normalize_public_key,
)
from kobo_courier.exceptions import ApiError, CourierError, KeyStoreError
from kobo_courier.keys import KeyStore, get_public_key_path
from kobo_courier.services.encrypt import create_encrypted_project, encrypt_project
from kobo_courier.xlsform import get_settings
from tests.fake_server import ASSET_UID, FakeKpi

OPENROSA_URL = 'https://kc.example.org'
runner = CliRunner()


@pytest.fixture
def client(server):
    with KpiClient(
        server.url, 'secret', server.transport, lambda delay: None
    ) as client:
        yield client


@pytest.fixture
def public_key():
    return generate_key_pair()[1].decode()


@pytest.fixture
def server():
    return FakeKpi()


@pytest.fixture
def xlsform(tmp_path):
    return _write_xlsform(tmp_path / 'My form.xlsx', {'form_title': 'My form'})


def test_create_key(tmp_path):
    path = tmp_path / 'keys/new.pem'
    key = KeyStore(tmp_path / 'config').create(path, passphrase='secret')

    # Windows has no such mode, the folder tells who can read the file
    if sys.platform != 'win32':
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert b'ENCRYPTED' in path.read_bytes()
    public_key = get_public_key_path(path).read_text(encoding='utf-8')
    assert normalize_public_key(public_key) == key.public_key
    assert KeyStore(tmp_path / 'config').find(public_key) == key


def test_new_key_goes_to_folder_of_application(tmp_path):
    key_store = KeyStore(tmp_path / 'config')
    key = key_store.create(name='survey')
    assert key.path == str(tmp_path / 'config/keys/survey.pem')
    assert get_public_key_path(Path(key.path)).exists()
    with pytest.raises(KeyStoreError, match='already called'):
        key_store.create(name='survey')
    # Another file has the name
    (tmp_path / 'config/keys/other.pem').write_text('precious', encoding='utf-8')
    key = key_store.create(name='other')
    assert key.path == str(tmp_path / 'config/keys/other-2.pem')
    with pytest.raises(KeyStoreError, match='needs a name'):
        key_store.create()


def test_key_name_has_no_spaces(tmp_path):
    """
    A name is typed in commands, e.g. `kobo-courier keys remove NAME`.
    """

    key_store = KeyStore(tmp_path / 'config')
    with pytest.raises(KeyStoreError, match="cannot have spaces, e.g. 'my-survey'"):
        key_store.create(name='my survey')
    key = key_store.create(name=' my-survey ')
    assert key.name == 'my-survey'
    assert key.path == str(tmp_path / 'config/keys/my-survey.pem')

    # The name of a file can have some, they are replaced
    path = tmp_path / 'My  form 2026.pem'
    key = key_store.create(path)
    assert key.name == 'My-form-2026'
    assert key_store.add(path).name == 'My-form-2026'
    assert key_store.add(path, name='form-2026').name == 'form-2026'
    with pytest.raises(KeyStoreError, match='cannot have spaces'):
        key_store.add(path, name='form 2026')
    assert [key.name for key in key_store.get_all()] == ['my-survey', 'form-2026']


def test_keys_are_registered_by_several_threads(tmp_path):
    key = KeyStore(tmp_path / 'config').create(tmp_path / 'key.pem')

    def _link(number):
        url = f'https://kf.example.org/a{number}'
        KeyStore(tmp_path / 'config').link(key.public_key, url, f'Survey {number}')

    with ThreadPoolExecutor(8) as executor:
        list(executor.map(_link, range(40)))
    key_store = KeyStore(tmp_path / 'config')
    assert len(key_store.find(key.public_key).projects) == 40
    # Nothing is left of the files that were written
    assert sorted(path.name for path in (tmp_path / 'config').iterdir()) == [
        'keys.json'
    ]


def test_load_key(tmp_path):
    def _never_called(key):
        raise AssertionError('The passphrase must not be asked for')

    key_store = KeyStore(tmp_path / 'config')
    # The passphrase is optional
    key = key_store.create(tmp_path / 'open.pem')
    assert key_store.load(key, _never_called)

    path = tmp_path / 'protected.pem'
    key = key_store.create(path, passphrase='first')
    key_store.set_passphrase(key, 'first', is_saved=False)
    assert key_store.load(key, _never_called)
    with pytest.raises(AssertionError):
        KeyStore(tmp_path / 'config').load(key, _never_called)
    key_store.set_passphrase(key, 'first', is_saved=True)
    assert KeyStore(tmp_path / 'config').load(key, _never_called)

    # The passphrase of the file changes
    private_key = load_private_key(path.read_bytes(), 'first')
    encryption = BestAvailableEncryption(b'second')
    path.write_bytes(
        private_key.private_bytes(Encoding.PEM, PrivateFormat.PKCS8, encryption)
    )
    assert key_store.load(key, lambda key: 'second')


def test_load_key_without_keyring(tmp_path):
    keyring.set_keyring(FailKeyring())
    key_store = KeyStore(tmp_path / 'config')
    key = key_store.create(tmp_path / 'protected.pem', passphrase='secret')
    assert key_store.load(key, lambda key: 'secret')
    with pytest.raises(KeyStoreError, match='asked for again the next time'):
        key_store.set_passphrase(key, 'secret', is_saved=True)
    assert key_store.load(key, lambda key: pytest.fail('asked again'))
    key_store.remove(key.name)


def test_create_key_never_replaces_file(tmp_path):
    path = tmp_path / 'key.pem'
    path.write_text('precious', encoding='utf-8')
    with pytest.raises(KeyStoreError, match='already exists'):
        KeyStore(tmp_path / 'config').create(path)
    assert path.read_text(encoding='utf-8') == 'precious'
    assert not get_public_key_path(path).exists()


def test_create_encrypted_project(server, client, xlsform, public_key):
    server.asset |= {'has_deployment': False, 'name': ''}
    project = create_encrypted_project(client, xlsform, public_key, OPENROSA_URL)

    assert project['deployment__encrypted']
    assert project['name'] == 'My form'
    assert project['content']['settings'] == {
        'public_key': normalize_public_key(public_key),
        'submission_url': f'{OPENROSA_URL}/submission',
    }


def test_encrypt_deployed_project(server, client, public_key):
    server.asset['content']['settings'] = {
        'style': 'pages',
        'submission_url': 'https://kc.another-server.org/submission',
    }
    settings = encrypt_project(client, ASSET_UID, public_key, OPENROSA_URL)['content'][
        'settings'
    ]
    assert settings['style'] == 'pages'
    assert settings['submission_url'] == f'{OPENROSA_URL}/submission'


def test_cannot_encrypt_project_with_submissions(server, client, public_key):
    server.add_submission(1, 'uuid-1', '<a/>')
    with pytest.raises(CourierError, match='already has 1 submissions'):
        encrypt_project(client, ASSET_UID, public_key, OPENROSA_URL)
    assert not any(request.method != 'GET' for request in server.requests)


def test_cannot_replace_key(server, client, public_key):
    server.asset['content']['settings'] = {
        'public_key': generate_key_pair()[1].decode()
    }
    with pytest.raises(CourierError, match='another key'):
        encrypt_project(client, ASSET_UID, public_key, OPENROSA_URL)
    assert not any(request.method != 'GET' for request in server.requests)


def test_import_error_is_shown(server, client, xlsform, public_key):
    server.import_result = {
        'status': 'error',
        'messages': {'error': 'Invalid node name: 1a'},
    }
    with pytest.raises(ApiError, match='Invalid node name: 1a'):
        create_encrypted_project(client, xlsform, public_key, OPENROSA_URL)


def test_project_is_not_created_twice(server, client, xlsform):
    server.failures = [httpx.ReadTimeout('slow')]
    with pytest.raises(ApiError):
        client.import_xlsform(xlsform)
    assert len(server.requests) == 1


def test_xlsform_settings(tmp_path, xlsform):
    assert get_settings(xlsform) == {'form_title': 'My form'}
    path = _write_xlsform(tmp_path / 'empty.xlsx', None)
    assert get_settings(path) == {}
    path = tmp_path / 'wrong.xlsx'
    path.write_text('not a workbook', encoding='utf-8')
    with pytest.raises(CourierError, match='not an Excel file'):
        get_settings(path)


def test_command_creates_keys(account, server, xlsform, tmp_path):
    server.asset |= {'has_deployment': False}
    key_path = tmp_path / 'new.pem'
    arguments = ['encrypt', str(xlsform), '--new-key', str(key_path)]

    result = runner.invoke(cli.app, arguments, input='n\n')
    assert result.exit_code == 1
    assert 'If that key is lost' in result.output
    assert not any(request.method != 'GET' for request in server.requests)

    result = runner.invoke(cli.app, ['encrypt', str(xlsform), '--key', 'new', '--yes'])
    assert result.exit_code == 0, result.output
    assert server.asset['deployment__encrypted']
    private_key = key_path.read_bytes()
    assert not any(private_key in request.content for request in server.requests)


def test_command_refuses_mismatched_keys(account, server, xlsform, tmp_path):
    (tmp_path / 'private.pem').write_bytes(generate_key_pair()[0])
    (tmp_path / 'public.pem').write_bytes(generate_key_pair()[1])
    result = runner.invoke(
        cli.app,
        [
            'encrypt',
            str(xlsform),
            '--yes',
            '--public-key',
            str(tmp_path / 'public.pem'),
            '--private-key',
            str(tmp_path / 'private.pem'),
        ],
    )
    assert isinstance(result.exception, KeyStoreError)
    assert KeyStore(tmp_path / 'config').get_all() == []


def test_command_keeps_key_of_xlsform(account, server, tmp_path):
    private_key, public_key = (key.decode() for key in generate_key_pair())
    server.asset |= {'has_deployment': False}
    server.asset['content']['settings'] = {'public_key': public_key}
    path = _write_xlsform(tmp_path / 'form.xlsx', {'public_key': public_key})
    (tmp_path / 'private.pem').write_text(private_key, encoding='utf-8')

    result = runner.invoke(
        cli.app,
        ['encrypt', str(path), '-y', '--private-key', str(tmp_path / 'private.pem')],
    )
    assert result.exit_code == 0, result.output
    settings = server.asset['content']['settings']
    assert settings['public_key'] == normalize_public_key(public_key)
    assert KeyStore(tmp_path / 'config').find(public_key)

    result = runner.invoke(cli.app, ['encrypt', ASSET_UID, '-y', '--key', 'private'])
    assert result.exit_code == 0, result.output

    (tmp_path / 'other.pem').write_bytes(generate_key_pair()[0])
    KeyStore(tmp_path / 'config').add(tmp_path / 'other.pem')
    result = runner.invoke(cli.app, ['encrypt', ASSET_UID, '-y', '--key', 'other'])
    assert 'is not the key of the form' in str(result.exception)


@pytest.fixture
def account(server, monkeypatch):
    monkeypatch.setattr(
        cli,
        'KpiClient',
        lambda url, token: KpiClient(url, token, server.transport, lambda delay: None),
    )
    arguments = ['accounts', 'add', 'work', '--kpi-url', server.url]
    result = runner.invoke(
        cli.app, [*arguments, '--openrosa-url', OPENROSA_URL], input='secret\ny\n'
    )
    assert result.exit_code == 0, result.output


def _write_xlsform(path, settings):
    workbook = openpyxl.Workbook()
    workbook.active.title = 'survey'
    workbook.active.append(['type', 'name', 'label'])
    workbook.active.append(['text', 'name', 'Name'])
    if settings is not None:
        sheet = workbook.create_sheet('settings')
        sheet.append(list(settings))
        sheet.append(list(settings.values()))
    workbook.save(path)
    return path
