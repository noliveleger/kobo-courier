import csv
import json
import re
import threading
import zipfile
from pathlib import Path

import httpx
import pytest
import typer
from cryptography.hazmat.primitives.serialization import (
    BestAvailableEncryption,
    Encoding,
    PrivateFormat,
)

from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.crypto import load_private_key
from kobo_courier.keys import KeyStore
from kobo_courier.ui.bridge import Bridge
from tests.encrypted_project import (
    ENKETO_SUBMISSIONS,
    KEY_PATH,
    add_encrypted_submissions,
)
from tests.fake_destination import COPY_UID, FakeDestination
from tests.fake_server import ASSET_UID, FakeKpi


class _SpiedLock:
    def __init__(self, waiting_calls):
        self._lock = threading.Lock()
        self._waiting_calls = waiting_calls

    def __enter__(self):
        self._waiting_calls.release()
        self._lock.acquire()

    def __exit__(self, *args):
        self._lock.release()


@pytest.fixture
def answers():
    """
    What the user answers each time that the page asks for a passphrase or a token.
    """

    return []


@pytest.fixture
def bridge(create_bridge, server):
    bridge = create_bridge()
    _get_data(bridge.add_account('work', server.url, server.url, ' secret '))
    return bridge


@pytest.fixture
def create_bridge(tmp_path, server, destination_server, events, answers):
    """
    Open the application. Another call is like opening it again later.
    """

    servers = {s.url: s for s in (server, destination_server)}

    def _create(emit=None):
        def _emit(name, detail):
            events.append((name, detail))
            if name in ('passphrase', 'token'):
                bridge.answer_question(*answers.pop(0))

        bridge = Bridge(
            tmp_path / 'config',
            tmp_path / 'storage',
            emit or _emit,
            lambda kind, filename: str(KEY_PATH),
            lambda url, token: KpiClient(url, token, servers[url].transport),
            lambda url, token: OpenRosaClient(url, token, servers[url].transport),
        )
        return bridge

    return _create


@pytest.fixture
def destination_server():
    return FakeDestination()


@pytest.fixture
def events():
    return []


@pytest.fixture
def server():
    return FakeKpi()


def test_accounts(bridge, server):
    state = _get_data(bridge.add_account('other', server.url, server.url, 'secret'))
    assert [(a['name'], a['isCurrent']) for a in state['accounts']] == [
        ('work', False),
        ('other', True),
    ]
    state = _get_data(bridge.use_account('work'))
    assert state['accounts'][0]['isCurrent']
    # The page never gets the tokens back
    assert 'secret' not in json.dumps(state)

    assert len(_get_data(bridge.remove_account('other'))['accounts']) == 1
    error = bridge.add_account('wrong', 'http://example.org', '', 'secret')['error']
    assert error == {
        'code': 'AccountError',
        'message': "'http://example.org' must use HTTPS",
    }


def test_accounts_saved_by_another_version(bridge, tmp_path):
    path = tmp_path / 'config/accounts.json'
    (account,) = json.loads(path.read_text(encoding='utf-8'))
    accounts = [account | {'sends_supplements': True}]
    # It had another name
    openrosa_url = accounts[0].pop('openrosa_url')
    accounts[0]['kc_url'] = openrosa_url
    path.write_text(json.dumps(accounts), encoding='utf-8')
    (account,) = _get_data(bridge.get_state())['accounts']
    assert account['name'] == 'work'
    assert bridge._accounts.get('work').openrosa_url == openrosa_url


def test_threads_of_server(bridge, server):
    state = _get_data(bridge.set_threads(server.url, 32))
    assert [account['threads'] for account in state['accounts']] == [32]
    for threads in (0, 33):
        result = bridge.set_threads(server.url, threads)
        assert 'between 1 and 32' in result['error']['message']
    assert 'error' in bridge.set_threads('https://other.example.org', 2)


def test_pull_encrypted_project(bridge, server, events, answers, tmp_path):
    add_encrypted_submissions(server)
    assert bridge.pull(ASSET_UID)['error']['code'] == 'MissingKeyError'

    path = _get_data(bridge.choose_file('key'))
    assert _get_data(bridge.add_key(ASSET_UID, path, '', '', False)) == KEY_PATH.stem
    (project,) = _get_data(bridge.get_projects())
    assert (project['keyNames'], project['downloadedCount']) == ([KEY_PATH.stem], 0)
    assert (project['keyAlert'], project['pullDate']) == (None, None)

    # The last one waits for the next download
    last_id, last_submission = server.submissions.popitem()
    result = _get_data(bridge.pull(ASSET_UID))
    count = len(ENKETO_SUBMISSIONS) - 1
    assert (result['downloadedCount'], result['stillEncryptedCount']) == (count, 0)
    assert result['isComplete']
    assert events[-1] == (
        'progress',
        {'uid': ASSET_UID, 'step': 'decrypt', 'done': count, 'total': count},
    )

    # It was encrypted before the form lost its key
    server.asset['deployment__encrypted'] = False
    server.submissions[last_id] = last_submission
    result = _get_data(bridge.pull(ASSET_UID))
    assert 'is not encrypted anymore' in result['keyAlert']
    assert result['downloadedCount'] == count + 1
    assert result['stillEncryptedCount'] == 0
    (project,) = _get_data(bridge.get_projects())
    assert 'is not encrypted anymore' in project['keyAlert']
    _get_data(bridge.unlink_keys(ASSET_UID))
    (project,) = _get_data(bridge.get_projects())
    assert (project['keyNames'], project['keyAlert']) == ([], None)


def test_key_names_of_project(bridge, server, tmp_path):
    add_encrypted_submissions(server)
    path = tmp_path / 'survey-2026.pem'
    path.write_bytes(KEY_PATH.read_bytes())
    last_id, last_submission = server.submissions.popitem()
    # It belongs to the project, but only the download finds out
    _get_data(bridge.register_key(str(path), '', '', False))
    (project,) = _get_data(bridge.get_projects())
    assert project['keyNames'] == []
    assert _get_data(bridge.pull(ASSET_UID))['keyNames'] == ['survey-2026']

    # E.g. its drive is unplugged
    path.unlink()
    (project,) = _get_data(bridge.get_projects())
    assert project['keyNames'] == []
    server.submissions[last_id] = last_submission
    error = bridge.pull(ASSET_UID)['error']
    assert error['code'] == 'MissingKeyFileError'
    assert str(path) in error['message']


def test_new_key_of_project(bridge, server, tmp_path):
    add_encrypted_submissions(server)
    _get_data(bridge.add_key(ASSET_UID, str(KEY_PATH), '', '', False))
    path = tmp_path / 'new.pem'
    _get_data(bridge.create_key(str(path), 'new', '', False))
    public_key = path.with_name('new-public.pem').read_text(encoding='utf-8')
    _get_data(bridge.remove_key('new'))
    server.versions['v3'] = {'survey': [], 'settings': {'public_key': public_key}}
    server.asset['deployed_version_id'] = 'v3'
    (project,) = _get_data(bridge.get_projects())
    assert 'is now encrypted with a key that is not registered' in project['keyAlert']

    # The previous key is not the answer to the question about the new one
    result = bridge.add_key(ASSET_UID, str(KEY_PATH), '', '', False, True)
    assert 'is not the key of the project' in result['error']['message']
    _get_data(bridge.add_key(ASSET_UID, str(path), '', '', False, True))
    (project,) = _get_data(bridge.get_projects())
    assert project['keyAlert'] is None


@pytest.mark.parametrize('passphrase', ['', 'secret'])
def test_remove_key_with_its_files(bridge, tmp_path, passphrase):
    path = tmp_path.resolve() / 'survey.pem'
    public_key_path = path.with_name('survey-public.pem')
    _get_data(bridge.create_key(str(path), 'survey', passphrase, False))
    (key,) = _get_data(bridge.get_keys())
    assert key['files'] == [str(path), str(public_key_path)]

    # Another key took its place, it must not be deleted
    pem = path.read_bytes()
    path.write_bytes(KEY_PATH.read_bytes())
    (key,) = _get_data(bridge.get_keys())
    assert (key['path'], key['files']) == (str(path), [])
    error = bridge.remove_key('survey', True)['error']
    assert error['code'] == 'MissingKeyFileError'
    assert path.read_bytes() == KEY_PATH.read_bytes()
    assert len(_get_data(bridge.get_keys())) == 1

    path.write_bytes(pem)
    _get_data(bridge.remove_key('survey', True))
    assert _get_data(bridge.get_keys()) == []
    assert not path.exists() and not public_key_path.exists()


def test_passphrase_is_asked_for(
    create_bridge, bridge, server, events, answers, tmp_path
):
    add_encrypted_submissions(server)
    key_store = KeyStore(tmp_path / 'config')
    path = tmp_path / 'protected.pem'
    private_key = load_private_key(KEY_PATH.read_bytes())
    path.write_bytes(_protect(private_key, b'open sesame'))
    error = bridge.add_key(ASSET_UID, str(path), '', '', False)['error']
    assert error['code'] == 'PassphraseError'
    _get_data(bridge.add_key(ASSET_UID, str(path), '', 'open sesame', False))

    bridge = create_bridge()
    answers[:] = [('secret', False), (None, False)]
    assert bridge.pull(ASSET_UID)['error']['code'] == 'CancelledError'

    events.clear()
    answers[:] = [('wrong', True), ('open sesame', True)]
    assert _get_data(bridge.pull(ASSET_UID))['stillEncryptedCount'] == 0
    questions = [detail for name, detail in events if name == 'passphrase']
    assert [question['error'] for question in questions] == [
        None,
        'The passphrase is wrong',
    ]

    # It was saved, the page is not asked anymore
    (key,) = key_store.get_all()
    assert key_store.load(key, lambda key: pytest.fail('asked again'))


def test_passphrase_is_kept_until_the_end(bridge, server, tmp_path):
    add_encrypted_submissions(server)
    path = tmp_path / 'protected.pem'
    private_key = load_private_key(KEY_PATH.read_bytes())
    path.write_bytes(_protect(private_key, b'open sesame'))
    _get_data(bridge.add_key(ASSET_UID, str(path), '', 'open sesame', False))
    # The page is not asked: there is no answer to give
    assert _get_data(bridge.pull(ASSET_UID))['stillEncryptedCount'] == 0

    (key,) = KeyStore(tmp_path / 'config').get_all()
    assert KeyStore(tmp_path / 'config').get_passphrase(key) is None


def test_token_is_asked_for(create_bridge, bridge, events, answers):
    _get_data(bridge.get_projects())
    assert not [name for name, _ in events if name == 'token']

    new_bridge = create_bridge()
    answers[:] = [(None, False)]
    assert new_bridge.get_projects()['error'] == {
        'code': 'CancelledError',
        'message': "The API token of 'work' is needed",
    }

    events.clear()
    answers[:] = [('wrong', True), (' secret ', False)]
    assert len(_get_data(new_bridge.get_projects())) == 1
    details = [detail for name, detail in events if name == 'token']
    assert [detail['error'] for detail in details] == [
        None,
        'The server did not accept the API token',
    ]
    assert (details[0]['account'], details[0]['username']) == ('work', 'ada')
    # Kept until the end, not longer
    _get_data(new_bridge.get_projects())

    answers[:] = [('secret', True)]
    _get_data(create_bridge().get_projects())
    _get_data(create_bridge().get_projects())


@pytest.mark.parametrize('answer,expected', [(None, 'error'), ('secret', 'data')])
def test_token_is_asked_for_once(create_bridge, bridge, answer, expected):
    """
    The page needs the projects and the plan of a transfer at the same time.
    """

    questions, results = [], []
    is_asked = threading.Event()
    # Released each time that a call is about to wait for its turn
    waiting_calls = threading.Semaphore(0)

    def _emit(name, detail):
        questions.append(name)
        is_asked.set()

    new_bridge = create_bridge(_emit)
    new_bridge._question_lock = _SpiedLock(waiting_calls)
    threads = [
        threading.Thread(
            target=lambda: results.append(new_bridge.get_projects()), daemon=True
        )
        for _ in range(2)
    ]
    for thread in threads:
        thread.start()
    assert all(waiting_calls.acquire(timeout=10) for _ in threads)
    assert is_asked.wait(10)
    new_bridge.answer_question(answer, False)
    for thread in threads:
        thread.join(10)
    assert [list(result) for result in results] == [[expected]] * 2
    assert questions == ['token']


def test_token_of_somebody_else(create_bridge, bridge, answers, events, tmp_path):
    path = tmp_path / 'config/accounts.json'
    text = path.read_text(encoding='utf-8')
    assert '"ada"' in text
    path.write_text(text.replace('"ada"', '"bob"'), encoding='utf-8')
    answers[:] = [('secret', False), (None, False)]
    assert 'error' in create_bridge().get_projects()
    assert events[-1][1]['error'] == "This API token belongs to 'ada', not to 'bob'"


def test_projects_have_a_status(bridge, server):
    def _get_status():
        (project,) = _get_data(bridge.get_projects())
        return project['status']

    assert _get_status() == 'deployed'
    server.asset['deployment__active'] = False
    assert _get_status() == 'archived'
    server.asset['has_deployment'] = False
    assert _get_status() == 'draft'


def test_pull(bridge, server, tmp_path):
    assert bridge.open_folder(ASSET_UID)['error']['code'] == 'ProjectNotPulledError'
    server.versions['v1'] = {'survey': []}
    server.add_submission(
        1,
        'uuid-1',
        f'<{ASSET_UID}><name>Ada</name>'
        f'<meta><instanceID>uuid:uuid-1</instanceID></meta></{ASSET_UID}>',
    )
    result = _get_data(bridge.pull(ASSET_UID))
    assert (result['createdCount'], result['problems']) == (1, [])
    (path,) = tmp_path.glob('storage/*/*/submissions/uuid-1/submission.xml')
    assert 'Ada' in path.read_text(encoding='utf-8')


def test_pull_with_problems(bridge, server, tmp_path):
    add_encrypted_submissions(server)
    _get_data(bridge.register_key(str(KEY_PATH), '', '', False))
    del server.attachments['att1x0']
    # Somebody else wrote the second one
    metadata, xml = server.submissions[2]
    signature = re.compile('(?<=ElementSignature>)[^<]+')
    other_signature = signature.search(server.submissions[3][1])[0]
    server.submissions[2] = (metadata, signature.sub(other_signature, xml))

    result = _get_data(bridge.pull(ASSET_UID))
    assert not result['isComplete']
    count = len(ENKETO_SUBMISSIONS)
    assert (result['createdCount'], result['decryptedCount']) == (count, count - 1)
    assert result['stillEncryptedCount'] == 1
    assert {x['message']: x['submissionsCount'] for x in result['problems']} == {
        'some files could not be downloaded, error 404 from the server': 1,
        'not decrypted, missing files': 1,
        'decrypted, but the signature could not be verified': 1,
    }

    # Both steps are in the same file, with the details of each submission
    (path,) = tmp_path.glob('storage/*/*/reports/*')
    assert result['log'] == str(path)
    log = path.read_text(encoding='utf-8')
    assert 'photo-1.jpg.enc: error 404' in log
    assert 'missing files: photo-1.jpg.enc' in log


def test_transfers_of_busy_server(bridge, server, destination_server, events):
    server.versions['v1'] = {'survey': [{'type': 'text', 'name': 'name'}]}
    server.add_submission(
        1, 'uuid-1', _xml('v1'), _validation_status={'uid': 'validation_status_on_hold'}
    )
    server.failures = [httpx.Response(502)]
    assert _get_data(bridge.pull(ASSET_UID))['isComplete']
    pauses = [detail for name, detail in events if name == 'pause']
    assert pauses == [
        {'uid': ASSET_UID, 'seconds': 1},
        {'uid': ASSET_UID, 'seconds': 0},
    ]

    url = destination_server.url
    _get_data(bridge.add_account('other', url, url, 'secret'))
    _get_data(bridge.use_account('work'))
    plan = _get_data(bridge.prepare_push(ASSET_UID, 'other', None))
    assert plan['statusesCount'] == 1
    events.clear()
    destination_server.failures = [httpx.Response(504), httpx.Response(503)]
    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', {}))
    assert not result['isComplete']
    assert 'is blocking us' in result['interruption']
    assert 'pause' in [name for name, _ in events]

    result = _get_data(bridge.push(ASSET_UID, 'other', COPY_UID, None, {}))
    assert (result['interruption'], result['isComplete']) == (None, True)
    assert result['statusesCount'] == 1
    plan = _get_data(bridge.prepare_push(ASSET_UID, 'other', COPY_UID))
    assert plan['statusesCount'] == 0


def test_push_project(bridge, server, destination_server, events):
    server.versions['v1'] = {'survey': [{'type': 'text', 'name': 'name'}]}
    server.add_submission(1, 'uuid-1', _xml('v1'))
    translation = {'language': 'en', 'source_language': 'fr', 'value': 'Hi'}
    server.advanced_features = [
        {
            'question_xpath': 'name',
            'action': 'manual_translation',
            'params': [{'language': 'en'}],
        }
    ]
    date = '2026-12-01T10:00:00Z'
    version = {'_data': translation, '_dateCreated': date, '_dateAccepted': date}
    server.supplements['uuid-1'] = {
        'name': {'manual_translation': {'en': {'_versions': [version]}}}
    }
    # It can be chosen before the download
    assert _get_data(bridge.get_targets('work', ASSET_UID)) == []
    assert _get_data(bridge.pull(ASSET_UID))['supplementsCount'] == 1
    url = destination_server.url
    _get_data(bridge.add_account('other', url, url, 'secret'))
    _get_data(bridge.use_account('work'))

    def _can_receive():
        (target,) = _get_data(bridge.get_targets('other', ASSET_UID))
        return target['refusal'] is None

    assert _get_data(bridge.get_targets('work', ASSET_UID)) == []
    assert not _can_receive()
    plan = _get_data(bridge.prepare_push(ASSET_UID, 'other', None))
    assert (plan['submissionsCount'], plan['versionsCount']) == (1, 1)
    assert (plan['supplementsCount'], plan['supplementsRefusal']) == (1, None)
    assert (plan['isEncrypted'], plan['losesEncryption']) == (False, False)
    assert not destination_server.asset['has_deployment']

    options = {'canSendSupplements': True}
    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', options))
    assert (result['isComplete'], result['targetUid']) == (True, COPY_UID)
    assert list(destination_server.submissions) == ['uuid:uuid-1']
    assert events[-1] == (
        'progress',
        {'uid': ASSET_UID, 'step': 'upload', 'done': 2, 'total': 2},
    )
    assert list(destination_server.supplements) == ['uuid-1']

    assert _get_data(bridge.prepare_push(ASSET_UID, 'other', None))['copyUids'] == [
        COPY_UID
    ]
    plan = _get_data(bridge.prepare_push(ASSET_UID, 'other', COPY_UID))
    assert (plan['submissionsCount'], plan['versionsCount']) == (0, 0)
    assert plan['supplementsCount'] == 0
    assert plan['supplementsRefusal'] == 'the other project already has them'

    assert _can_receive()
    destination_server.asset['deployment__active'] = False
    assert not _can_receive()
    # The first transfer to the copy was interrupted before its form was deployed
    destination_server.asset['has_deployment'] = False
    assert _can_receive()
    assert _get_data(bridge.get_targets('other', None))[0]['refusal']


def test_has_supplements(bridge, server):
    feature = {'question_xpath': 'name', 'action': 'manual_translation', 'params': []}
    # `None` is for a server that does not know them
    for features in (None, [], [feature]):
        server.advanced_features = features
        assert _get_data(bridge.has_supplements(ASSET_UID)) == bool(features)
    assert not [r for r in server.requests if '/data/' in r.url.path]

    # What was downloaded can still be sent without its server
    _get_data(bridge.pull(ASSET_UID))
    server.failures = [httpx.Response(503)]
    assert _get_data(bridge.has_supplements(ASSET_UID))


def test_error_log(bridge, server, destination_server, monkeypatch):
    server.versions['v1'] = {'survey': [{'type': 'text', 'name': 'name'}]}
    for submission_id, version_uid in ((1, 'v1'), (2, 'é'), (3, 'é')):
        uuid = f'uuid-{submission_id}'
        xml = _xml(version_uid).replace('uuid-1', uuid)
        server.add_submission(submission_id, uuid, xml)
    _get_data(bridge.pull(ASSET_UID))
    url = destination_server.url
    _get_data(bridge.add_account('other', url, url, 'secret'))
    _get_data(bridge.use_account('work'))

    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', {}))
    assert not result['isComplete']
    (error,) = result['errors']
    assert error['submissionsCount'] == 2
    assert 'does not have the version é' in error['message']
    assert (result['sentCount'], result['failedCount']) == (1, 2)

    with Path(result['errorLog']).open(encoding='utf-8-sig', newline='') as file:
        assert list(csv.reader(file)) == [
            ['rootUuid', 'error'],
            ['uuid-2', error['message']],
            ['uuid-3', error['message']],
        ]

    opened_paths = []
    monkeypatch.setattr(typer, 'launch', lambda path: opened_paths.append(path))
    _get_data(bridge.open_log(result['errorLog']))
    assert opened_paths == [result['errorLog']]
    monkeypatch.setattr(typer, 'launch', lambda path: 1)
    error = bridge.open_log(result['errorLog'])['error']
    assert 'cannot be opened' in error['message']


def test_push_export(bridge, destination_server, tmp_path):
    url = destination_server.url
    _get_data(bridge.add_account('other', url, url, 'secret'))
    destination_server.deploy({'survey': [{'type': 'text', 'name': 'name'}]})
    path = tmp_path / 'export.zip'
    with zipfile.ZipFile(path, 'w') as file:
        file.writestr('one/submission.xml', _xml('d1').replace(ASSET_UID, COPY_UID))
        record = {'folder': 'one', 'draft': True, 'instanceID': 'uuid:uuid-1'}
        file.writestr('meta.json', json.dumps([record]))

    plan = _get_data(bridge.prepare_push(str(path), 'other', COPY_UID))
    assert (plan['submissionsCount'], plan['draftsCount']) == (0, 1)
    assert plan['otherFormIds'] == []
    options = {'canSendDrafts': True}
    result = _get_data(bridge.push(str(path), 'other', COPY_UID, None, options))
    assert result['sentCount'] == 1
    # Nobody checked the draft. The name of each one is only in the log
    (warning,) = result['warnings']
    assert warning['submissionsCount'] == 1
    assert 'they are drafts' in warning['message']
    assert '- one' in Path(result['log']).read_text(encoding='utf-8')
    assert (result['errors'], result['errorLog']) == ([], None)

    plan = _get_data(bridge.prepare_push(str(path), 'work', ASSET_UID))
    assert plan['otherFormIds'] == [COPY_UID]


def test_encrypt(bridge, server, tmp_path):
    path = _get_data(bridge.get_new_key_path('survey-2026'))
    assert path == str(tmp_path / 'config/keys/survey-2026.pem')
    error = bridge.create_key(path, 'survey 2026', 'secret', True)['error']
    assert 'cannot have spaces' in error['message']
    key_name = _get_data(bridge.create_key(path, 'survey-2026', 'secret', True))
    assert key_name == 'survey-2026'
    assert [key['name'] for key in _get_data(bridge.get_keys())] == [key_name]
    error = bridge.create_key(path, 'another', '', False)['error']
    assert error['code'] == 'KeyStoreError'

    server.asset.update(has_deployment=False, content={'survey': [], 'settings': {}})
    plan = _get_data(bridge.prepare_encryption(ASSET_UID))
    assert plan == {'name': 'Survey', 'hasPublicKey': False, 'keyName': None}
    assert 'Choose the key' in bridge.encrypt(ASSET_UID, '', None)['error']['message']
    project = _get_data(bridge.encrypt(ASSET_UID, 'Renamed', key_name))
    assert project == {'uid': ASSET_UID, 'name': 'Renamed'}
    assert server.asset['deployment__encrypted']
    (key,) = KeyStore(tmp_path / 'config').get_all()
    assert list(key.projects.values()) == ['Renamed']

    _get_data(bridge.remove_key(key_name))
    assert _get_data(bridge.get_keys()) == []
    # Its file is left untouched
    assert Path(path).exists()


def _get_data(result):
    assert 'error' not in result, result
    # pywebview sends it as JSON
    return json.loads(json.dumps(result['data']))


def _protect(private_key, passphrase):
    return private_key.private_bytes(
        Encoding.PEM, PrivateFormat.PKCS8, BestAvailableEncryption(passphrase)
    )


def _xml(version_uid):
    return (
        f'<{ASSET_UID} id="{ASSET_UID}"><name>Ada</name>'
        f'<__version__>{version_uid}</__version__>'
        f'<meta><instanceID>uuid:uuid-1</instanceID></meta></{ASSET_UID}>'
    )
