import re
import stat
import sys
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from kobo_courier.api.kpi import KpiClient
from kobo_courier.constants import DEFAULT_THREADS
from kobo_courier.crypto import generate_key_pair, normalize_public_key
from kobo_courier.exceptions import ApiError, AuthenticationError
from kobo_courier.keys import KeyStore, get_fingerprint
from kobo_courier.services.constants import PULL_BATCH_SIZE
from kobo_courier.services.decrypt import MissingKeyError, decrypt_project
from kobo_courier.services.pull import pull_project
from kobo_courier.storage import ProjectStore
from tests.encrypted_project import (
    ENKETO_SUBMISSIONS,
    KEY_PATH,
    add_encrypted_submissions,
)
from tests.fake_server import ASSET_UID, FakeKpi


@pytest.fixture
def server():
    server = FakeKpi()
    server.versions['v1'] = {
        'survey': [
            {'type': 'text', '$autoname': 'name'},
            {'type': 'begin_group', '$autoname': 'home'},
            {'type': 'begin_repeat', '$autoname': 'people'},
            {'type': 'text', '$autoname': 'age'},
            {'type': 'begin_repeat', '$autoname': 'pets'},
            {'type': 'text', '$autoname': 'species'},
            {'type': 'end_repeat'},
            {'type': 'end_repeat'},
            {'type': 'end_group'},
        ],
        'settings': {},
    }
    return server


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path / 'storage', FakeKpi.url, ASSET_UID)


def test_decrypt_finds_key_of_project(server, store, tmp_path):
    """
    Plain and encrypted submissions live side by side when a project was
    encrypted after it had received submissions.
    """

    add_encrypted_submissions(server)
    server.add_submission(99, 'uuid-99', _xml('uuid-99', '<name>Plain</name>'))
    _pull(server, store)

    key_store = KeyStore(tmp_path / 'config')
    with pytest.raises(MissingKeyError):
        decrypt_project(store, key_store, _never_called)
    _add_unrelated_key(key_store, tmp_path)
    key_store.add(KEY_PATH, 'survey')
    report = decrypt_project(store, key_store, _never_called)
    assert report.decrypted == len(ENKETO_SUBMISSIONS)
    assert len(report.recovered) == 3
    assert report.failed == []
    assert report.unverified == []

    report = decrypt_project(store, key_store, _never_called)
    assert (report.decrypted, report.unchanged) == (0, len(ENKETO_SUBMISSIONS))

    entries = [entry for entry in store.get_entries() if entry.is_encrypted]
    texts = [
        (store.get_decrypted_dir(entry) / 'submission.xml').read_text(encoding='utf-8')
        for entry in entries
    ]
    assert len(texts) == len(ENKETO_SUBMISSIONS)
    assert any('Zoé, été, Ωμέγα, 日本語 and 👍' in text for text in texts)


def test_decrypt_reports_missing_file(server, store, tmp_path):
    add_encrypted_submissions(server)
    del server.attachments['att1x0']
    report = _pull(server, store)
    assert [entry.id for entry in report.incomplete] == [1]
    assert 'photo-1.jpg.enc: error 404 from the server' in str(report)

    key_store = KeyStore(tmp_path / 'config')
    key_store.add(KEY_PATH)
    report = decrypt_project(store, key_store, _never_called)
    assert [entry.id for entry in report.failed] == [1]
    assert report.decrypted == len(ENKETO_SUBMISSIONS) - 1
    assert 'missing files: photo-1.jpg.enc' in str(report)
    assert 'photo-1.jpg.enc' in store.get_entries()[0].decryption_error


def test_pull_needs_private_key(server, store, tmp_path):
    add_encrypted_submissions(server)
    key_store = KeyStore(tmp_path / 'config')
    _add_unrelated_key(key_store, tmp_path)
    with pytest.raises(MissingKeyError, match='expected: [0-9a-f]{4}:'):
        _pull(server, store, key_store)
    assert store.get_entries() == []
    assert server.count_requests('/data/') == 0

    key_store.add(KEY_PATH)
    assert _pull(server, store, key_store).created == len(ENKETO_SUBMISSIONS)


def test_pull_warns_when_key_changes(server, store, tmp_path):
    """
    Whoever can deploy the form chooses who can read the new submissions, and
    Collect and Enketo tell nobody.
    """

    add_encrypted_submissions(server)
    key_store = KeyStore(tmp_path / 'config')
    key_store.add(KEY_PATH, 'survey')
    assert _pull(server, store, key_store).key_change is None

    new_key_path = tmp_path / 'new.pem'
    private_pem, public_pem = generate_key_pair()
    new_key_path.write_bytes(private_pem)
    public_key = normalize_public_key(public_pem.decode())
    server.versions['v3'] = {'survey': [], 'settings': {'public_key': public_key}}
    server.asset['deployed_version_id'] = 'v3'
    report = _pull(server, store, key_store)
    assert report.key_change.public_key == public_key
    assert str(report).startswith(
        "Warning: The form of the project 'Survey' is now encrypted with a key that "
        f'is not registered ({get_fingerprint(public_key)})'
    )
    # The user changed it
    key_store.add(new_key_path)
    assert _pull(server, store, key_store).key_change is None

    server.asset['deployment__encrypted'] = False
    report = _pull(server, store, key_store)
    assert 'is not encrypted anymore' in str(report)
    assert [key.name for key in report.key_change.previous_keys] == ['survey', 'new']
    # It does not use the keys anymore
    key_store.unlink('survey', ASSET_UID)
    key_store.unlink('new', ASSET_UID)
    assert _pull(server, store, key_store).key_change is None
    assert _pull(server, store, key_store).key_change is None


def test_folder_is_like_enketo_export(server, store, tmp_path):
    """
    Each folder holds `submission.xml` and the attachments, nothing else, and
    `submission.xml` starts with the declaration that KPI looks for.
    """

    add_encrypted_submissions(server)
    server.add_submission(
        9, 'uuid-9', _xml('uuid-9'), {'submission.xml': b'<a/>', 'A.jpg': b'1'}
    )
    _pull(server, store)
    key_store = KeyStore(tmp_path / 'config')
    key_store.add(KEY_PATH)
    decrypt_project(store, key_store, _never_called)

    submissions_dir = store.directory / 'submissions'
    assert sorted(path.name for path in submissions_dir.iterdir()) == [
        'root-1',
        'root-2',
        'root-3',
        'root-4',
        'root-5',
        'uuid-9',
    ]
    assert sorted(p.name for p in (submissions_dir / 'uuid-9').iterdir()) == [
        'A.jpg',
        'att9x0-submission.xml',
        'submission.xml',
    ]
    decrypted_dir = store.directory / 'decrypted/root-1'
    assert sorted(path.name for path in decrypted_dir.iterdir()) == [
        'photo-1.jpg',
        'photo-2.jpg',
        'submission.xml',
    ]
    for path in store.directory.glob('*/*/submission.xml'):
        assert path.read_bytes().startswith(b'<?xml')

    assert store.get_entries()[5].files == {
        'att9x0-submission.xml': 'submission.xml',
        'A.jpg': 'A.jpg',
    }
    assert sorted(path.name for path in store.directory.iterdir()) == [
        '.courier',
        'decrypted',
        'project',
        'submissions',
    ]
    assert [path.name for path in (store.directory / '.courier').iterdir()] == [
        'courier.sqlite3'
    ]
    assert (tmp_path / 'storage/.gitignore').read_text(encoding='utf-8') == '*\n'


def test_old_folder_is_reorganized(server, store, tmp_path):
    server.form_media['f1'] = b'list'
    server.asset['files'] = [_get_form_media('f1', 'list.csv')]
    server.add_submission(1, 'uuid-1', _xml('uuid-1'), {'photo.jpg': b'photo'})
    _pull(server, store)
    entries, project, versions = (
        store.get_entries(),
        store.get_project(),
        store.get_versions(),
    )

    # As older versions of the application left it
    directory = store.directory
    for path in (directory / 'project').iterdir():
        path.rename(directory / path.name)
    (directory / '.courier/courier.sqlite3').rename(directory / 'courier.sqlite3')
    (directory / 'project').rmdir()
    (directory / '.courier').rmdir()
    (directory / 'manifest.json').write_text('{}', encoding='utf-8')
    (directory / 'staging/left').mkdir(parents=True)

    # The window reads the same project in several threads
    with ThreadPoolExecutor(8) as executor:
        stores = executor.map(
            lambda _: ProjectStore(tmp_path / 'storage', server.url, ASSET_UID),
            range(8),
        )
        for new_store in stores:
            assert new_store.get_entries() == entries
            assert new_store.get_project() == project
            assert new_store.get_versions() == versions
            assert [path.read_bytes() for path in new_store.get_project_files()] == [
                b'list'
            ]
    assert sorted(path.name for path in directory.iterdir()) == [
        '.courier',
        'project',
        'submissions',
    ]

    # Nothing is downloaded again
    server.requests.clear()
    report = _pull(server, new_store)
    assert (report.unchanged, report.new_versions) == (1, 0)
    assert server.count_requests('/attachments/|content|versions/v') == 0


@pytest.mark.skipif(sys.platform != 'win32', reason='the dot is enough elsewhere')
def test_folder_of_application_is_hidden(store):
    store.initialize()
    attributes = (store.directory / '.courier').stat().st_file_attributes
    assert attributes & stat.FILE_ATTRIBUTE_HIDDEN
    # It must not be in the way of the application
    store.initialize()
    assert store.get_copies('') == []


def test_pull_does_not_send_token_to_storage(server, store):
    server.add_submission(1, 'uuid-1', _xml('uuid-1'), {'photo.jpg': b'photo'})
    _pull(server, store)

    storage_requests = [
        r for r in server.requests if r.url.host == 'storage.example.org'
    ]
    assert len(storage_requests) == 1
    assert 'Authorization' not in storage_requests[0].headers
    assert (_get_dir(store, 1) / 'photo.jpg').read_bytes() == b'photo'


def test_pull_keeps_attachments_inside_their_folder(server, store):
    server.add_submission(
        1, 'uuid-1', _xml('uuid-1'), {'../../../evil.txt': b'1', '..': b'2'}
    )
    _pull(server, store)

    assert sorted(p.name for p in _get_dir(store, 1).iterdir()) == [
        '.._.._.._evil.txt',
        '_',
        'submission.xml',
    ]


def test_pull_only_downloads_changes(server, store):
    for submission_id in range(1, 6):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid), {'a.txt': b'a'})
    # Smaller than what the client asks for, as on a server with a lower limit
    server.page_size = 2
    report = _pull(server, store)
    assert (report.created, report.unchanged) == (5, 0)
    # Only for the pages of the list, see `SUBMISSION_FIELDS`
    assert server.supplement_reads == 3

    server.requests.clear()
    report = _pull(server, store)
    assert (report.created, report.updated, report.unchanged) == (0, 0, 5)
    assert server.count_requests('/attachments/|versions/v1') == 0

    # One is edited, one is validated, one is deleted
    server.add_submission(2, 'uuid-2b', _xml('uuid-2b', '<name>New</name>'))
    server.submissions[3][0]['_validation_status'] = {'uid': 'approved'}
    deleted_submission = server.submissions.pop(4)
    report = _pull(server, store)
    assert (report.updated, report.statuses, report.unchanged) == (1, 1, 2)
    assert report.deleted == 1
    assert '1 new validation statuses' in str(report)
    assert server.count_requests('/attachments/|format=xml') == 1
    assert store.get_entries()[2].validation_status == 'approved'
    assert b'New' in (_get_dir(store, 2) / 'submission.xml').read_bytes()
    assert (_get_dir(store, 4) / 'submission.xml').exists()

    server.submissions[4] = deleted_submission
    report = _pull(server, store)
    assert (report.updated, report.deleted) == (1, 0)
    assert not any(s.is_deleted for s in store.get_entries())


def test_pull_updates_form_without_new_submissions(server, store):
    server.add_submission(1, 'uuid-1', _xml('uuid-1'))
    server.form_media['f1'] = b'old'
    server.asset['files'] = [_get_form_media('f1', 'list.csv')]
    assert _pull(server, store).new_versions == 1

    # The newest version comes first
    server.versions = {'v2': {'survey': [], 'settings': {}}, **server.versions}
    server.form_media['f2'] = b'new'
    server.asset |= {'name': 'New', 'files': [_get_form_media('f2', 'list.csv')]}
    report = _pull(server, store)
    assert (report.created, report.updated, report.new_versions) == (0, 0, 1)
    assert '1 new versions of the form downloaded' in str(report)
    assert store.get_project()['name'] == 'New'
    assert [version['uid'] for version in store.get_versions()] == ['v2', 'v1']
    assert [path.read_bytes() for path in store.get_project_files()] == [b'new']

    report = _pull(server, store)
    assert 'versions' not in str(report)


def test_pull_resumes_after_interruption(server, store):
    for submission_id in range(1, 4):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid))

    def _interrupt(done, total):
        if done == 2:
            raise KeyboardInterrupt

    with pytest.raises(KeyboardInterrupt):
        _pull(server, store, on_progress=_interrupt)
    report = _pull(server, store)
    # What the other threads had started was finished
    assert report.unchanged >= 2
    assert report.created + report.unchanged == 3


def test_pull_survives_malformed_xml(server, store):
    """
    A page cannot be parsed when one of its submissions is malformed, so smaller ones
    are asked for.
    """

    server.add_submission(1, 'uuid-1', _xml('uuid-1', '<name>Ada</name>'))
    server.add_submission(2, 'uuid-other', _xml('uuid-2', '<name>Zoé</name>'))
    _pull(server, store)

    assert b'Ada' in (_get_dir(store, 1) / 'submission.xml').read_bytes()
    xml = (_get_dir(store, 2) / 'submission.xml').read_text(encoding='utf-8')
    assert 'Zoé' in xml


@pytest.mark.parametrize('problem', ('lost', 'malformed'))
def test_other_submissions_of_page_are_not_asked_for_one_by_one(server, store, problem):
    for submission_id in range(1, 51):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid))
    if problem == 'lost':
        server.lost_ids = {17}
    else:
        metadata, xml = server.submissions[17]
        server.submissions[17] = (metadata, xml.replace('</', '<', 1))
    report = _pull(server, store)
    assert report.created == 49
    assert report.unavailable == ['uuid-17 (id 17)']
    assert server.count_requests(r'/data/\d+/') == 1
    assert server.count_requests('/data/.*format=xml') <= 15


def test_request_is_sent_again_after_temporary_error(server):
    server.failures = [
        httpx.Response(504),
        httpx.ConnectError('down'),
        httpx.Response(429, headers={'Retry-After': '7'}),
    ]
    delays = []
    with KpiClient(server.url, 'secret', server.transport, delays.append) as client:
        assert client.get_username() == 'ada'
    assert len(server.requests) == 4
    assert 7 in delays


def test_request_is_sent_again_only_once_after_server_crash(server):
    server.failures = [httpx.Response(500)] * 10
    with (
        KpiClient(server.url, 'secret', server.transport, lambda delay: None) as client,
        pytest.raises(ApiError),
    ):
        client.get_username()
    assert len(server.requests) == 2


@pytest.mark.parametrize(
    'failure',
    (
        {'status_code': 503},
        {'status_code': 400, 'html': '<h1>Too many requests</h1>'},
    ),
)
@pytest.mark.parametrize('refused', ('list', 'file'))
def test_pull_stops_when_firewall_blocks(server, store, failure, refused):
    count = 2 * PULL_BATCH_SIZE
    for submission_id in range(1, count + 1):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid), {'a.jpg': b'a'})
    pattern = {'list': r'/data/.*%24in.*', 'file': '/attachments/'}[refused]
    handle = server._handle
    blocked_count = 0

    def _block_after_third(request):
        nonlocal blocked_count
        if server.count_requests(pattern) >= 3:
            blocked_count += 1
            return httpx.Response(**failure)
        return handle(request)

    server._handle = _block_after_third
    report = _pull(server, store)
    assert not report.is_complete
    assert 'is blocking us' in report.interruption
    assert 'Stopped before the end. The server is blocking us' in str(report)
    assert report.created == len(store.get_entries()) < count
    # Only what was sent before the first answer
    assert blocked_count <= DEFAULT_THREADS

    server._handle = handle
    assert _pull(server, store).is_complete
    assert len(store.get_entries()) == count
    assert not any(entry.missing_files for entry in store.get_entries())


def test_pull_stops_when_server_fails_too_often(server, store):
    for submission_id in range(1, 201):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid), {'a.jpg': b'a'})
    handle = server._handle

    def _fail_on_files(request):
        match = re.search(r'/attachments/att(\d+)x', str(request.url))
        if match and int(match[1]) <= 15:
            return httpx.Response(500)
        return handle(request)

    server._handle = _fail_on_files
    report = _pull(server, store, threads=1)
    assert 'failed on 10 of the last 10' in report.interruption
    assert (report.created, len(report.incomplete)) == (10, 10)

    # These ones do not prevent the others from coming
    report = _pull(server, store, threads=1)
    assert len(store.get_entries()) == 200
    assert report.created == 190
    server._handle = handle
    assert _pull(server, store).is_complete


def test_request_is_not_sent_again_after_final_error(server):
    with (
        KpiClient(server.url, 'wrong', server.transport) as client,
        pytest.raises(AuthenticationError),
    ):
        client.get_username()
    assert len(server.requests) == 1


def test_request_gives_up(server):
    server.failures = [httpx.Response(502)] * 10
    with (
        KpiClient(server.url, 'secret', server.transport, lambda delay: None) as client,
        pytest.raises(ApiError),
    ):
        client.get_username()
    # Five pauses in a row changed nothing
    assert len(server.requests) == 6


def _add_unrelated_key(key_store, tmp_path):
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    path = tmp_path / 'unrelated.pem'
    path.write_bytes(
        private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.BestAvailableEncryption(b'passphrase'),
        )
    )
    key_store.add(path, passphrase='passphrase')


def _get_dir(store, submission_id):
    (entry,) = [e for e in store.get_entries() if e.id == submission_id]
    return store.get_submission_dir(entry)


def _never_called(key):
    raise AssertionError(f'The passphrase of {key.name} must not be asked for')


def _get_form_media(uid, filename):
    return {
        'uid': uid,
        'file_type': 'form_media',
        'metadata': {'filename': filename},
    }


def _pull(server, store, key_store=None, **kwargs):
    if key_store is None:
        key_store = KeyStore(store.directory.parent / 'pull-config')
        key_store.add(KEY_PATH)
    with KpiClient(
        server.url, 'secret', server.transport, lambda delay: None
    ) as client:
        return pull_project(client, store, key_store, **kwargs)


def _xml(uuid, data=''):
    return (
        f'<{ASSET_UID} id="{ASSET_UID}">{data}'
        f'<meta><instanceID>uuid:{uuid}</instanceID></meta></{ASSET_UID}>'
    )
