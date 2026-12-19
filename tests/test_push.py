import json
import os
import zipfile

import httpx
import pytest
from lxml import etree

from kobo_courier.api.constants import MAX_ATTEMPTS_WHEN_BUSY
from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.constants import DEFAULT_THREADS, MAX_USELESS_PAUSES
from kobo_courier.crypto import generate_key_pair, normalize_public_key
from kobo_courier.enketo import open_export
from kobo_courier.exceptions import CourierError, KeyChangedError
from kobo_courier.keys import KeyStore
from kobo_courier.services.decrypt import MissingKeyError, decrypt_project
from kobo_courier.services.destination import Destination
from kobo_courier.services.pull import pull_project
from kobo_courier.services.push import (
    PushOptions,
    PushReport,
    check_source_key,
    create_copy,
    get_pending_entries,
    push_export,
    push_project,
)
from kobo_courier.storage import ProjectStore
from tests.fake_destination import (
    COPY_UID,
    FORMHUB_UUID,
    MAX_CONTENT_LENGTH,
    FakeDestination,
)
from tests.fake_server import ASSET_UID, FakeKpi

KC_URL = 'https://kc.other.example.org'


@pytest.fixture
def destination_server():
    return FakeDestination()


@pytest.fixture
def key_store(tmp_path):
    return KeyStore(tmp_path / 'config')


@pytest.fixture
def server():
    """
    A project whose photo question was renamed twice.
    """

    server = FakeKpi()
    server.versions = {  # Newest first, like the API
        'v3': _form('photo_c'),
        'v2': _form('photo_b'),
        'v1': _form('photo_a'),
    }
    return server


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path / 'storage', FakeKpi.url, ASSET_UID)


def test_conflict_is_reported(server, store, key_store, destination_server):
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v3'))
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v3'))
    destination_server.submissions['uuid:theirs'] = {
        'xml': b'other',
        'files': {},
        'root_uuid': 'uuid:uuid-1',
    }
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, False)
    assert 'another version of this submission' in report.failed['uuid-1']
    # It can be sent again once the conflict is solved
    assert [e.id for e in get_pending_entries(store, _get_key())] == [1]


def test_copy_keeps_versions(server, store, key_store, destination_server):
    server.asset['files'] = [
        {
            'uid': 'f1',
            'file_type': 'form_media',
            'metadata': {'filename': 'logo.png'},
        },
        {
            'uid': 'f2',
            'file_type': 'map_layer',
            'description': 'Villages',
            'metadata': {'filename': 'villages.geojson'},
        },
    ]
    server.form_media |= {'f1': b'logo', 'f2': b'villages'}
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v1'))
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v3'))
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.copied_versions, report.sent, report.is_complete) == (3, 2, True)
    assert report.warnings == {}
    assert destination_server.form_media == {'logo.png': b'logo'}
    assert destination_server.map_layers == {'villages.geojson': b'villages'}
    assert sorted(destination_server.file_descriptions) == ['Villages', 'default']
    assert [
        [row['name'] for row in content['survey'] if row['type'] == 'image']
        for content in destination_server.versions.values()
    ] == [['photo_a'], ['photo_b'], ['photo_c']]

    root = _get_sent(destination_server, 'uuid-1')
    assert root.tag == root.get('id') == COPY_UID
    assert root.get('submissionDate') == '2026-12-01T10:00:00'
    assert root.findtext('formhub/uuid') == FORMHUB_UUID
    assert root.findtext('__version__') == 'd1'
    assert root.findtext('name') == 'Zoé'
    assert _get_sent(destination_server, 'uuid-2').findtext('__version__') == 'd3'


def test_copy_sends_its_data_to_its_own_server(
    server, store, key_store, destination_server
):
    """
    The form of the original may say where Collect sends the data.
    """

    for content in server.versions.values():
        content['settings'] = {'submission_url': 'https://kc.original.org/submission'}
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    assert {
        content['settings']['submission_url']
        for content in destination_server.versions.values()
    } == {f'{KC_URL}/submission'}
    assert not destination_server.asset['deployment__encrypted']


def test_interrupted_deployment_is_carried_on(
    server, store, key_store, destination_server
):
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    server.versions = {'v4': _form('photo_d'), **server.versions}
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v4'))
    _pull(server, store, key_store)

    # The form is changed, then the server fails to deploy it
    destination_server.deployment_failures = [httpx.Response(500)]
    assert _send(store, key_store, destination_server).interruption
    assert destination_server.asset['version_id'] == 'draft'
    report = _send(store, key_store, destination_server)
    assert (report.copied_versions, report.sent, report.is_complete) == (1, 1, True)
    assert _get_sent(destination_server, 'uuid-1').findtext('__version__') == 'd4'

    # Somebody else changes the form without deploying it
    destination_server.asset |= {'content': _form('other'), 'version_id': 'draft'}
    server.versions = {'v5': _form('photo_e'), **server.versions}
    _pull(server, store, key_store)
    with pytest.raises(CourierError, match='was changed there'):
        _send(store, key_store, destination_server)


def test_files_of_project_are_added_to_copy(
    server, store, key_store, destination_server
):
    server.asset['files'] = [_get_project_file('f1', 'form_media', 'logo.png')]
    server.form_media['f1'] = b'logo'
    _pull(server, store, key_store)
    # It fails when the copy is created, the push that follows adds it
    destination_server.file_failures = [httpx.Response(500)]
    report = _send_to_copy(store, key_store, destination_server)
    assert (report.warnings, destination_server.form_media) == (
        {},
        {'logo.png': b'logo'},
    )

    # The original gets a layer, and no new version: it has to be deployed again
    server.asset['files'].append(
        _get_project_file('f2', 'map_layer', 'villages.geojson')
    )
    server.form_media['f2'] = b'villages'
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert destination_server.map_layers == {'villages.geojson': b'villages'}
    assert 'Redeploy it in KoboToolbox' in str(report)
    assert _send(store, key_store, destination_server).warnings == {}

    server.asset['files'].append(_get_project_file('f3', 'form_media', 'list.csv'))
    server.form_media['f3'] = b'list'
    _pull(server, store, key_store)
    destination_server.file_failures = [httpx.Response(400, json={'detail': 'No'})]
    report = _send(store, key_store, destination_server)
    assert 'could not get' in str(report) and 'list.csv' in str(report)


def test_unreadable_submission_is_left_out(
    server, store, key_store, destination_server
):
    server.versions = {'v1': _form('photo_a')}
    for submission_id in (1, 2, 3):
        uuid = f'uuid-{submission_id}'
        xml = _xml(uuid, 'v1', photo_a='a.jpg')
        server.add_submission(submission_id, uuid, xml, {'a.jpg': b'a'})
    _pull(server, store, key_store)
    first_entry, second_entry, _ = store.get_entries()
    (store.get_submission_dir(first_entry) / 'submission.xml').write_text('<broken')
    (store.get_submission_dir(second_entry) / 'a.jpg').unlink()

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, report.interruption) == (1, None)
    assert 'submission.xml cannot be read' in report.failed['uuid-1']
    assert 'its files cannot be read' in report.failed['uuid-2']


def test_progress_reaches_the_end(server, store, key_store, destination_server):
    _add_submissions(server, 3)
    for submission, _ in server.submissions.values():
        submission['_validation_status'] = {'uid': 'validation_status_approved'}
    _pull(server, store, key_store)
    # Another version of the first one is there
    destination_server.submissions['uuid:theirs'] = {
        'xml': b'<other/>',
        'files': {},
        'root_uuid': 'uuid:uuid-1',
    }
    progress = []

    def _on_progress(done, total):
        progress.append((done, total))

    report = _send_to_copy(
        store, key_store, destination_server, on_progress=_on_progress
    )
    assert (report.sent, report.statuses.sent) == (2, 2)
    # Two submissions and three statuses, one of them left out
    done, total = progress[-1]
    assert done == total == 5

    # The account cannot validate them anymore
    server.submissions[2][0]['_validation_status'] = {}
    _pull(server, store, key_store)
    destination_server.asset |= {
        'owner__username': 'bob',
        'effective_permissions': [
            {'codename': 'view_submissions'},
            {'codename': 'add_submissions'},
        ],
    }
    progress.clear()
    report = _send(store, key_store, destination_server, on_progress=_on_progress)
    assert report.statuses.refusal
    # The one that changed, and the one of the first submission, still left out
    done, total = progress[-1]
    assert done == total == 2


def test_copy_gets_new_versions(server, store, key_store, destination_server):
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)

    server.versions = {'v4': _form('photo_d'), **server.versions}
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v4'))
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert (report.copied_versions, report.sent) == (1, 1)
    assert _get_sent(destination_server, 'uuid-1').findtext('__version__') == 'd4'

    # Somebody changes the form of the copy
    destination_server.deploy(_form('something_else'))
    server.versions = {'v5': _form('photo_e'), **server.versions}
    _pull(server, store, key_store)
    with pytest.raises(CourierError, match='was changed there'):
        _send(store, key_store, destination_server)


@pytest.mark.parametrize(
    'meta, root_uuid, expected_uuid',
    [
        # Never edited
        ('<instanceID>uuid:new</instanceID>', 'new', 'new'),
        # Edited
        (
            (
                '<instanceID>uuid:new</instanceID><rootUuid>uuid:root</rootUuid>'
                '<deprecatedID>uuid:old</deprecatedID>'
            ),
            'root',
            'root',
        ),
        # Edited, the XML does not say what the original uuid was, but the API does
        (
            '<instanceID>uuid:new</instanceID><deprecatedID>uuid:old</deprecatedID>',
            'root',
            'root',
        ),
    ],
)
def test_edited_submission_becomes_new(
    server, store, key_store, destination_server, meta, root_uuid, expected_uuid
):
    xml = _xml('new', 'v3').replace('<instanceID>uuid:new</instanceID>', meta)
    server.add_submission(1, 'new', xml, **{'meta/rootUuid': f'uuid:{root_uuid}'})
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, True)
    meta_node = _get_sent(destination_server, expected_uuid).find('meta')
    assert [(node.tag, node.text) for node in meta_node] == [
        ('instanceID', f'uuid:{expected_uuid}')
    ]


def test_edit_replaces_previous_data(server, store, key_store, destination_server):
    _add_submissions(server, 2)
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    destination_server.statuses['uuid:uuid-1'] = 'validation_status_approved'

    # Twice, to check that the second one replaces the first one
    for uuid, name in (('edit-1', 'Ada'), ('edit-2', 'Eve')):
        _edit_submission(server, uuid, name)
        _pull(server, store, key_store)
        report = _send(store, key_store, destination_server)
        assert (report.updated, report.sent, report.unchanged) == (1, 0, 1)
        assert report.is_complete
        assert '1 edited submissions updated' in str(report)
        assert destination_server.submissions.keys() == {f'uuid:{uuid}', 'uuid:uuid-2'}
        assert _get_sent(destination_server, uuid).findtext('name') == name
        assert get_pending_entries(store, _get_key()) == []
    meta = _get_sent(destination_server, 'edit-2').find('meta')
    assert {node.tag: node.text for node in meta} == {
        'instanceID': 'uuid:edit-2',
        'rootUuid': 'uuid:uuid-1',
        'deprecatedID': 'uuid:edit-1',
    }


def test_edit_of_submission_edited_before_first_transfer(
    server, store, key_store, destination_server
):
    _add_submissions(server, 1)
    _edit_submission(server, 'edit-1', 'Ada')
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    assert list(destination_server.submissions) == ['uuid:uuid-1']

    _edit_submission(server, 'edit-2', 'Eve')
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert (report.updated, report.is_complete) == (1, True)
    assert list(destination_server.submissions) == ['uuid:edit-2']


def test_edit_only_sends_new_files(server, store, key_store, destination_server):
    server.versions = {'v1': _form('photo_a', 'photo_b')}
    xml = _xml('uuid-1', 'v1', photo_a='a.jpg')
    server.add_submission(1, 'uuid-1', xml, {'a.jpg': b'a'})
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)

    xml = _xml('edit-1', 'v1', photo_a='a.jpg', photo_b='b.jpg').replace(
        '</instanceID>',
        '</instanceID><rootUuid>uuid:uuid-1</rootUuid>'
        '<deprecatedID>uuid:uuid-1</deprecatedID>',
    )
    files = {'a.jpg': b'a', 'b.jpg': b'b'}
    server.add_submission(1, 'edit-1', xml, files, **{'meta/rootUuid': 'uuid:uuid-1'})
    server.requests.clear()
    _pull(server, store, key_store)
    # The photo that was there already is not downloaded again
    assert server.count_requests('/attachments/') == 1

    report = _send(store, key_store, destination_server)
    assert (report.updated, report.is_complete) == (1, True)
    assert destination_server.posted_files[-1] == ['b.jpg']
    assert destination_server.submissions['uuid:edit-1']['files'] == files


def test_project_filled_from_elsewhere(
    server, store, key_store, destination_server, tmp_path
):
    """
    Another computer, or another tool, sent the submissions before.
    """

    server.add_submission(
        1, 'uuid-1', _xml('uuid-1', 'v3', photo_c='c.jpg'), {'c.jpg': b'c'}
    )
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v3'))
    server.add_submission(3, 'uuid-3', _xml('uuid-3', 'v3'))
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    sent = destination_server.submissions
    # Another computer, whose upload was interrupted
    sent['uuid:uuid-1']['files'] = {}
    # Another tool, which wrote another XML
    sent['uuid:uuid-2']['xml'] = b'<other/>'
    del sent['uuid:uuid-3']

    other_store = ProjectStore(tmp_path / 'other', FakeKpi.url, ASSET_UID)
    _pull(server, other_store, key_store)
    posts_count = destination_server.posts_count
    report = _send(other_store, key_store, destination_server)
    assert (report.sent, report.unchanged, report.is_complete) == (2, 1, True)
    assert destination_server.posts_count == posts_count + 2
    assert sent['uuid:uuid-1']['files'] == {'c.jpg': b'c'}
    assert get_pending_entries(other_store, _get_key()) == []

    # It knows them now, and sends what changes
    _edit_submission(server, 'edit-2', 'Ada', submission_id=2)
    _pull(server, other_store, key_store)
    report = _send(other_store, key_store, destination_server)
    assert (report.updated, report.is_complete) == (1, True)
    assert _get_sent(destination_server, 'edit-2').findtext('name') == 'Ada'


def test_older_version_from_elsewhere_is_replaced(
    server, store, key_store, destination_server
):
    _add_submissions(server, 1)
    _edit_submission(server, 'edit-1', 'Ada')
    # Another tool sent this version, then the submission was edited again
    destination_server.deploy(_form('photo_c'))
    destination_server.submissions['uuid:edit-1'] = {
        'xml': b'<other/>',
        'files': {},
        'root_uuid': 'uuid:uuid-1',
    }
    _edit_submission(server, 'edit-2', 'Eve')
    _pull(server, store, key_store)

    report = _send(store, key_store, destination_server)
    assert (report.updated, report.is_complete) == (1, True)
    assert list(destination_server.submissions) == ['uuid:edit-2']


def test_few_submissions_are_asked_for(destination_server):
    destination_server.deploy(_form('photo_a'))
    with _connect(destination_server) as destination:
        destination.asset['deployment__submission_count'] = 5000
        assert destination.get_summaries({'a', 'b'}) == {}
        destination.asset['deployment__submission_count'] = 50
        assert destination.get_summaries({'a', 'b'}) == {}
    first_query, second_query = destination_server.queries
    assert first_query['meta/rootUuid'] == {'$in': ['uuid:a', 'uuid:b']}
    assert 'meta/rootUuid' not in second_query


def test_edit_is_not_sent_over_another_one(
    server, store, key_store, destination_server
):
    _add_submissions(server, 1)
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    (submission,) = destination_server.submissions.values()
    destination_server.submissions = {
        'uuid:theirs': {**submission, 'root_uuid': 'uuid:uuid-1'}
    }
    _edit_submission(server, 'edit-1', 'Ada')
    _pull(server, store, key_store)

    posts_count = destination_server.posts_count
    report = _send(store, key_store, destination_server)
    assert 'edited here and in the project' in report.failed['uuid-1']
    assert (report.updated, destination_server.posts_count) == (0, posts_count)

    destination_server.submissions = {}
    report = _send(store, key_store, destination_server)
    assert 'does not have it anymore' in report.failed['uuid-1']
    assert destination_server.posts_count == posts_count


def test_edit_during_transfer_is_not_lost(server, store, key_store, destination_server):
    """
    Somebody edits the submission in the project right before ours arrives.
    """

    _add_submissions(server, 1)
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    _edit_submission(server, 'edit-1', 'Ada')
    _pull(server, store, key_store)

    receive = destination_server._receive

    def _receive(request):
        if request.method == 'POST' and 'uuid:theirs' not in (
            destination_server.submissions
        ):
            submission = destination_server.submissions.pop('uuid:uuid-1')
            destination_server.submissions['uuid:theirs'] = {
                **submission,
                'root_uuid': 'uuid:uuid-1',
                'old_uuids': ['uuid:uuid-1'],
            }
        return receive(request)

    destination_server._receive = _receive
    report = _send(store, key_store, destination_server)
    assert 'edited here and in the project' in report.failed['uuid-1']
    assert list(destination_server.submissions) == ['uuid:theirs']


def test_edit_resumes_after_interruption(server, store, key_store, destination_server):
    """
    The project got the edit, but only some of its files.
    """

    server.versions = {'v1': _form('photo_a', 'photo_b')}
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v1'))
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)

    contents = {f'{name}.jpg': os.urandom(MAX_CONTENT_LENGTH) for name in 'ab'}
    xml = _xml('edit-1', 'v1', photo_a='a.jpg', photo_b='b.jpg')
    metadata = {'meta/rootUuid': 'uuid:uuid-1'}
    server.add_submission(1, 'edit-1', xml, contents, **metadata)
    _pull(server, store, key_store)
    _fail_after_first_request(destination_server, 402)
    assert _send(store, key_store, destination_server).interruption
    (submission,) = destination_server.submissions.values()
    assert len(submission['files']) == 1

    report = _send(store, key_store, destination_server)
    assert (report.updated, report.is_complete) == (1, True)
    assert submission['files'] == contents
    assert get_pending_entries(store, _get_key()) == []


def test_edit_that_cannot_be_sent(server, store, key_store, destination_server):
    key = generate_key_pair()[1].decode()
    _add_submissions(server, 1)
    _pull(server, store, key_store)
    destination_server.deploy(_form('photo_c', public_key=key))
    _send(store, key_store, destination_server)
    _edit_submission(server, 'edit-1', 'Ada')
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert 'encrypted project cannot be edited' in report.failed['uuid-1']

    destination_server.deploy(_form('photo_c'))
    destination_server.asset |= {
        'owner__username': 'bob',
        'effective_permissions': [
            {'codename': 'view_submissions'},
            {'codename': 'add_submissions'},
        ],
    }
    report = _send(store, key_store, destination_server)
    assert 'not allowed to edit' in report.failed['uuid-1']


def test_encrypted_data_is_encrypted_again(
    server, store, key_store, destination_server, tmp_path
):
    """
    The data goes from an encrypted project to another one with a different key,
    and never in plain text.
    """

    first_key = key_store.create(tmp_path / 'first.pem')
    second_key = key_store.create(tmp_path / 'second.pem')
    server.add_submission(
        1, 'uuid-1', _xml('uuid-1', 'v3', photo_c='a é.jpg'), {'a é.jpg': b'photo'}
    )
    _pull(server, store, key_store)

    encrypted_form = _form('photo_c', public_key=first_key.public_key)
    destination_server.deploy(encrypted_form)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, True)
    (sent,) = destination_server.submissions.values()
    assert 'Zoé'.encode() not in sent['xml']
    assert b'photo' not in b''.join(sent['files'].values())

    # What was received is now the original of another transfer
    second_store = _pull_from(destination_server, key_store, tmp_path, encrypted_form)
    other_server = FakeDestination()
    # Not the project that received them, which uses the first key now
    other_server.url = 'https://third.example.org'
    with pytest.raises(CourierError, match='not an encrypted project'):
        _deploy_and_send(second_store, key_store, other_server, _form('photo_c'))
    assert other_server.submissions == {}

    other_server = FakeDestination()
    other_form = _form('photo_c', public_key=second_key.public_key)
    key_store.remove(first_key.name)
    with pytest.raises(MissingKeyError):
        _deploy_and_send(second_store, key_store, other_server, other_form)
    assert other_server.submissions == {}

    key_store.add(tmp_path / 'first.pem')
    report = _send(second_store, key_store, other_server)
    assert (report.sent, report.warnings) == (1, {})
    third_store = _pull_from(other_server, key_store, tmp_path / 'third', other_form)
    report = decrypt_project(third_store, key_store, _never_called)
    assert (report.decrypted, report.unverified) == (1, [])
    (entry,) = third_store.get_entries()
    directory = third_store.get_decrypted_dir(entry)
    assert (directory / 'a é.jpg').read_bytes() == b'photo'
    root = etree.fromstring((directory / 'submission.xml').read_bytes())
    assert root.findtext('name') == 'Zoé'
    assert root.findtext('meta/instanceID') == 'uuid:uuid-1'


def test_push_refuses_key_that_changed(
    server, store, key_store, destination_server, tmp_path
):
    """
    The data would be encrypted here for whoever replaced the key of the form.
    """

    key = key_store.create(tmp_path / 'key.pem')
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v3'))
    _pull(server, store, key_store)
    destination_server.deploy(_form('photo_c', public_key=key.public_key))
    assert _send(store, key_store, destination_server).sent == 1

    _, other_public_key = generate_key_pair()
    other_form = _form(
        'photo_c', public_key=normalize_public_key(other_public_key.decode())
    )
    destination_server.deploy(other_form)
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v3'))
    _pull(server, store, key_store)
    with pytest.raises(KeyChangedError, match='not registered') as error:
        _send(store, key_store, destination_server)
    assert (error.value.asset_uid, error.value.previous_key_names) == (
        COPY_UID,
        ['key'],
    )
    assert len(destination_server.submissions) == 1

    # Nor can the project that sends them pass its new key to a new copy
    key_form = _form('photo_c', public_key=key.public_key)
    server.versions = {'v5': other_form, 'v4': key_form, **server.versions}
    _pull(server, store, key_store)
    key_store.link(key.public_key, store.key, 'Survey')
    with pytest.raises(KeyChangedError):
        check_source_key(store, key_store)


def test_enketo_export(tmp_path, store, key_store, destination_server):
    destination_server.deploy(_form('photo_a'))
    destination_server.deploy(_form('photo_b'))
    edited = _xml('uuid-2', 'd2').replace(
        '</meta>', '<deprecatedID>uuid:old</deprecatedID></meta>'
    )
    path = _write_export(
        tmp_path,
        {
            'one': (_xml('uuid-1', 'd1', photo_a='a.jpg'), {'a.jpg': b'a'}, {}),
            'two': (edited, {}, {}),
            'three': (_xml('uuid-3', 'd2'), {}, {'draft': True}),
            'four': (_xml('uuid-4', 'v9'), {}, {}),
            'five': (_xml('uuid-5', 'd2'), {}, {'failed files': ['b.jpg']}),
        },
        lost_id='uuid:uuid-6',
    )

    with open_export(path) as export:
        assert export.form_ids == {ASSET_UID}
        with _connect(destination_server) as destination:
            report = push_export(
                store, export, destination, key_store, _never_called, PushOptions()
            )
    assert (report.sent, report.drafts, report.is_complete) == (3, 1, False)
    assert list(report.failed) == ['four']
    assert 'does not have the version v9' in report.failed['four']
    assert destination_server.submissions['uuid:uuid-1']['files'] == {'a.jpg': b'a'}
    text = str(report)
    assert 'original uuid is unknown' in text
    assert 'five: b.jpg' in text
    assert 'six (uuid:uuid-6)' in text

    # Each error has a uuid, also the one of a submission that is not in the file
    assert [error.root_uuid for error in report.errors] == [
        'uuid-2',
        'uuid-4',
        'uuid-6',
    ]
    summary = report.describe(has_errors=False)
    assert 'five: b.jpg' in summary
    assert not any(f'- {name}' in summary for name in ('two', 'four', 'six'))

    # Nothing is known of the original, so the submission keeps its current uuid
    meta = _get_sent(destination_server, 'uuid-2').find('meta')
    assert [node.tag for node in meta] == ['instanceID']


def test_enketo_drafts(tmp_path, store, key_store, destination_server):
    """
    The drafts of an encrypted project are in plain text, and they are encrypted
    without its private key.
    """

    _, public_key = generate_key_pair()
    destination_server.deploy(_form('photo_a', public_key=public_key.decode()))
    xml = _xml('uuid-1', 'd1', photo_a='a.jpg')
    path = _write_export(
        tmp_path, {'one': (xml, {'a.jpg': b'photo'}, {'draft': True})}, 'uuid:uuid-6'
    )

    def _push(options):
        with (
            open_export(path) as export,
            _connect(destination_server) as destination,
        ):
            return push_export(
                store, export, destination, key_store, _never_called, options
            )

    report = _push(PushOptions())
    assert (report.sent, report.drafts) == (0, 1)
    assert '1 left out because they are drafts' in str(report)
    assert destination_server.submissions == {}

    report = _push(PushOptions(can_send_drafts=True))
    assert (report.sent, report.drafts) == (1, 0)
    assert 'although they are drafts' in str(report)
    (sent,) = destination_server.submissions.values()
    assert 'Zoé'.encode() not in sent['xml']
    assert sorted(sent['files']) == ['a.jpg.enc', 'submission.xml.enc']
    assert b'photo' not in b''.join(sent['files'].values())

    report = _push(PushOptions(can_send_drafts=True))
    assert (report.sent, report.unchanged) == (0, 1)


def test_files_are_sent_while_server_accepts_them(
    server, store, key_store, destination_server
):
    """
    An edit never changes `__version__`, it only adds the deployed version to
    `meta/formVersions`.

    The first submission was edited once, and all its files can be kept. The second
    one was edited again with a third version. Its second file is lost: the server
    only looks at the version it was collected with and at the deployed one.
    """

    for submission_id, version_uid, form_versions, data in (
        (1, 'v1', 'v1 v2', {'photo_a': 'a.jpg', 'photo_b': 'b.jpg'}),
        (
            2,
            'v1',
            'v1 v2 v3',
            {'photo_a': 'a.jpg', 'photo_b': 'b.jpg', 'photo_c': 'c.jpg'},
        ),
    ):
        uuid = f'uuid-{submission_id}'
        xml = _xml(uuid, version_uid, **data).replace(
            '</meta>', f'<formVersions>{form_versions}</formVersions></meta>'
        )
        files = {name: name.encode() for name in data.values()}
        server.add_submission(submission_id, uuid, xml, files)
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (2, False)
    sent = destination_server.submissions
    assert set(sent['uuid:uuid-1']['files']) == {'a.jpg', 'b.jpg'}
    assert set(sent['uuid:uuid-2']['files']) == {'a.jpg', 'c.jpg'}
    assert b'<formVersions>d1 d2</formVersions>' in sent['uuid:uuid-1']['xml']
    lost_history, lost_files = sorted(report.warnings.values(), key=len, reverse=True)
    assert sorted(lost_history) == ['uuid-1', 'uuid-2']
    assert lost_files == ['uuid-2: b.jpg']
    (error,) = report.errors
    assert error.root_uuid == 'uuid-2'
    assert str(error).endswith(': b.jpg')
    assert report.count_errors() == [(error.message, 1)]


def test_same_errors_are_counted():
    report = PushReport(
        failed={'one': '/uuid-1/ failed', 'two': '/uuid-2/ failed', 'three': 'refused'},
        root_uuids={'one': 'uuid-1', 'two': 'uuid-2'},
    )
    assert report.count_errors() == [('/…/ failed', 2), ('refused', 1)]
    # Nobody knows its uuid
    assert report.errors[0].root_uuid == 'three'


def test_large_files_are_sent_separately(server, store, key_store, destination_server):
    contents = {f'{name}.jpg': os.urandom(MAX_CONTENT_LENGTH // 2) for name in 'ab'}
    server.versions = {'v1': _form('photo_a', 'photo_b')}
    xml = _xml('uuid-1', 'v1', photo_a='a.jpg', photo_b='b.jpg')
    server.add_submission(1, 'uuid-1', xml, contents)
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, destination_server.posts_count) == (1, 2)
    assert destination_server.submissions['uuid:uuid-1']['files'] == contents


@pytest.mark.parametrize('status_code', (402, 413, 504))
def test_encrypted_upload_is_resumed(
    server, store, key_store, destination_server, status_code
):
    """
    The files that were not sent must be encrypted with the same key as the others.
    """

    contents = _add_large_submission(server)
    _pull(server, store, key_store)
    _, public_key = generate_key_pair()
    form = _form('photo_a', 'photo_b', public_key=public_key.decode())
    destination_server.deploy(form)
    _fail_after_first_request(destination_server, status_code)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (0, False)
    submission = destination_server.submissions['uuid:uuid-1']
    xml = submission['xml']
    assert len(submission['files']) == 1

    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, True)
    assert submission['xml'] == xml
    assert submission['files'].keys() == {
        *(f'{name}.enc' for name in contents),
        'submission.xml.enc',
    }
    assert _get_uploads(store) == []
    assert _send(store, key_store, destination_server).unchanged == 1


def test_encrypted_upload_of_submission_edited_since(
    server, store, key_store, destination_server
):
    _add_large_submission(server)
    _pull(server, store, key_store)
    _, public_key = generate_key_pair()
    form = _form('photo_a', 'photo_b', public_key=public_key.decode())
    destination_server.deploy(form)
    _fail_after_first_request(destination_server, 402)
    _send(store, key_store, destination_server)

    server.submissions[1][0]['_uuid'] = 'uuid-edited'
    _pull(server, store, key_store)
    # The project gets the rest of what it has, and the report tells about the edit
    for _ in range(2):
        report = _send(store, key_store, destination_server)
        assert 'edited since it was uploaded' in report.failed['uuid-1']
        assert len(destination_server.submissions['uuid:uuid-1']['files']) == 3


def test_refused_upload_is_not_kept(server, store, key_store, destination_server):
    _add_large_submission(server)
    _pull(server, store, key_store)
    _, public_key = generate_key_pair()
    form = _form('photo_a', 'photo_b', public_key=public_key.decode())
    destination_server.deploy(form)
    destination_server.failures = [httpx.Response(400)]
    assert list(_send(store, key_store, destination_server).failed) == ['uuid-1']
    assert _get_uploads(store) == []
    assert _send(store, key_store, destination_server).sent == 1


def test_files_of_encrypted_submission_are_checked(
    server, store, key_store, destination_server, tmp_path
):
    """
    The project got the submission from another computer.
    """

    _add_large_submission(server)
    _pull(server, store, key_store)
    _, public_key = generate_key_pair()
    form = _form('photo_a', 'photo_b', public_key=public_key.decode())
    destination_server.deploy(form)
    _send(store, key_store, destination_server)

    def _send_from_another_computer(name):
        other_store = ProjectStore(tmp_path / name, FakeKpi.url, ASSET_UID)
        _pull(server, other_store, key_store)
        return _send(other_store, key_store, destination_server)

    report = _send_from_another_computer('second')
    assert (report.unchanged, report.is_complete, report.warnings) == (1, True, {})

    destination_server.submissions['uuid:uuid-1']['files'].pop('b.jpg.enc')
    report = _send_from_another_computer('third')
    assert (report.unchanged, report.is_complete) == (0, False)
    assert 'not all its files' in report.failed['uuid-1']

    destination_server.is_data_visible = False
    report = _send_from_another_computer('fourth')
    assert (report.unchanged, report.is_complete) == (1, True)
    assert 'your account cannot see' in str(report)


def test_encrypted_upload_of_export_is_resumed(
    tmp_path, store, key_store, destination_server
):
    _, public_key = generate_key_pair()
    form = _form('photo_a', 'photo_b', public_key=public_key.decode())
    destination_server.deploy(form)
    contents = {f'{name}.jpg': os.urandom(MAX_CONTENT_LENGTH) for name in 'ab'}
    xml = _xml('uuid-1', 'd1', photo_a='a.jpg', photo_b='b.jpg')
    path = _write_export(tmp_path, {'one': (xml, contents, {})}, 'uuid:uuid-6')

    def _push():
        with (
            open_export(path) as export,
            _connect(destination_server) as destination,
        ):
            return push_export(
                store, export, destination, key_store, _never_called, PushOptions()
            )

    _fail_after_first_request(destination_server, 402)
    assert 'reached the limit' in _push().interruption
    assert _push().sent == 1
    assert len(destination_server.submissions['uuid:uuid-1']['files']) == 3
    assert _get_uploads(store) == []


def test_project_that_is_not_deployed(server, store, key_store, destination_server):
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v1'))
    _pull(server, store, key_store)
    with pytest.raises(CourierError, match='is a draft'):
        _send(store, key_store, destination_server)
    _send_to_copy(store, key_store, destination_server)

    # The new version must not be deployed, the submissions would be refused
    destination_server.asset['deployment__active'] = False
    versions_count = len(destination_server.versions)
    server.versions = {'v4': _form('photo_d'), **server.versions}
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v4'))
    _pull(server, store, key_store)
    with pytest.raises(CourierError, match='is archived'):
        _send(store, key_store, destination_server)
    assert len(destination_server.versions) == versions_count


def test_push_resumes_after_error(server, store, key_store, destination_server):
    for submission_id in range(1, 5):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid, 'v3'))
    _pull(server, store, key_store)
    # The first one is sent again, the second one stops everything
    destination_server.failures = [httpx.Response(504), httpx.Response(402)]

    report = _send_to_copy(store, key_store, destination_server, threads=1)
    assert 'reached the limit' in report.interruption
    assert not report.is_complete
    assert len(destination_server.submissions) == report.sent < 4

    report = _send(store, key_store, destination_server)
    assert (report.copied_versions, report.is_complete) == (0, True)
    assert len(destination_server.submissions) == 4

    posts_count = destination_server.posts_count
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.unchanged) == (0, 4)
    assert destination_server.posts_count == posts_count


@pytest.mark.parametrize(
    'failure',
    (
        {'status_code': 503},
        {'status_code': 400, 'html': '<h1>Too many requests</h1>'},
    ),
)
def test_push_stops_when_firewall_blocks(
    server, store, key_store, destination_server, failure
):
    _add_submissions(server, 20)
    _pull(server, store, key_store)
    destination_server.failures = [httpx.Response(**failure)] * DEFAULT_THREADS

    report = _send_to_copy(store, key_store, destination_server)
    assert 'is blocking us' in report.interruption
    assert 'Stopped before the end. The server is blocking us' in str(report)
    assert (report.sent, report.failed, report.is_complete) == (0, {}, False)
    # The other requests were sent at the same time
    assert destination_server.posts_count <= DEFAULT_THREADS

    destination_server.failures = []
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (20, True)


def test_push_stops_when_server_fails_too_often(
    server, store, key_store, destination_server
):
    _add_submissions(server, 30)
    _pull(server, store, key_store)
    receive = destination_server._receive
    broken_ids = [f'uuid-{submission_id}<'.encode() for submission_id in range(1, 13)]

    def _receive(request):
        content = request.read()
        if any(broken_id in content for broken_id in broken_ids):
            destination_server.posts_count += 1
            return httpx.Response(500)
        return receive(request)

    destination_server._receive = _receive
    report = _send_to_copy(store, key_store, destination_server, threads=1)
    assert 'failed on 10 of the last 10' in report.interruption
    assert (report.sent, len(report.failed)) == (0, 10)
    # Each one was tried twice
    assert destination_server.posts_count == 20

    # They do not prevent the others from being sent
    report = _send(store, key_store, destination_server)
    assert report.sent == 18
    destination_server._receive = receive
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (12, True)


def test_push_stops_when_server_stays_busy(
    server, store, key_store, destination_server
):
    _add_submissions(server, 4)
    _pull(server, store, key_store)
    destination_server.failures = [httpx.Response(504)] * 100
    report = _send_to_copy(store, key_store, destination_server, threads=1)
    assert 'too busy' in report.interruption
    assert (report.sent, report.failed) == (0, {})
    assert destination_server.posts_count == 6

    destination_server.failures = []
    assert _send(store, key_store, destination_server).is_complete


def test_submission_that_blocks_server_is_left_out(
    server, store, key_store, destination_server
):
    _add_submissions(server, 8)
    _pull(server, store, key_store)
    receive = destination_server._receive
    attempts_count = 0

    def _receive(request):
        nonlocal attempts_count
        if b'uuid-2<' in request.read():
            attempts_count += 1
            return httpx.Response(504)
        return receive(request)

    destination_server._receive = _receive
    report = _send_to_copy(store, key_store, destination_server, threads=2)
    assert (report.sent, report.interruption) == (7, None)
    assert report.failed.keys() == {'uuid-2'}
    # At least one of the others has to go well first. Before that, five pauses in a
    # row that changed nothing would have stopped everything
    assert MAX_ATTEMPTS_WHEN_BUSY <= attempts_count <= 1 + MAX_USELESS_PAUSES


def test_push_to_existing_project(server, store, key_store, destination_server):
    """
    The versions are recognized by their content, and the form is not changed.
    """

    other_labels = _form('photo_c')
    other_labels['survey'][0]['label'] = ['Full name']
    destination_server.deploy(_form('photo_a'))
    destination_server.deploy(other_labels)
    server.add_submission(1, 'uuid-1', _xml('uuid-1', 'v1'))
    server.add_submission(2, 'uuid-2', _xml('uuid-2', 'v2'))
    server.add_submission(3, 'uuid-3', _xml('uuid-3', 'v3'))
    _pull(server, store, key_store)

    report = _send(store, key_store, destination_server)
    assert (report.copied_versions, report.sent) == (0, 2)
    assert 'does not have the version v2' in report.failed['uuid-2']
    assert _get_sent(destination_server, 'uuid-1').findtext('__version__') == 'd1'
    assert _get_sent(destination_server, 'uuid-3').findtext('__version__') == 'd2'


def test_version_is_required(server, store, key_store, destination_server):
    server.add_submission(1, 'uuid-1', _xml('uuid-1', None))
    _pull(server, store, key_store)

    report = _send_to_copy(store, key_store, destination_server)
    assert report.sent == 0
    assert 'which version of the form' in report.failed['uuid-1']
    assert report.has_unknown_versions

    options = PushOptions(is_version_optional=True)
    report = _send(store, key_store, destination_server, options)
    assert (report.sent, report.is_complete) == (1, True)
    assert 'Uploaded with the current version' in str(report)
    assert _get_sent(destination_server, 'uuid-1').findtext('__version__') == 'd3'


def _add_submissions(server, count):
    for submission_id in range(1, count + 1):
        uuid = f'uuid-{submission_id}'
        server.add_submission(submission_id, uuid, _xml(uuid, 'v3'))


def _add_large_submission(server):
    """
    Add a submission that needs several requests, and return its files.
    """

    contents = {f'{name}.jpg': os.urandom(MAX_CONTENT_LENGTH) for name in 'ab'}
    server.versions = {'v1': _form('photo_a', 'photo_b')}
    xml = _xml('uuid-1', 'v1', photo_a='a.jpg', photo_b='b.jpg')
    server.add_submission(1, 'uuid-1', xml, contents)
    return contents


def _connect(destination_server):
    transport = destination_server.transport
    kpi = KpiClient(destination_server.url, 'secret', transport, lambda delay: None)
    openrosa = OpenRosaClient(KC_URL, 'secret', transport, lambda delay: None)
    return _Connection(kpi, openrosa)


class _Connection:

    def __init__(self, kpi, openrosa):
        self.clients = kpi, openrosa

    def __enter__(self):
        return Destination(*self.clients, COPY_UID)

    def __exit__(self, *args):
        for client in self.clients:
            client.close()


def _deploy_and_send(store, key_store, destination_server, form):
    destination_server.deploy(form)
    return _send(store, key_store, destination_server)


def _edit_submission(server, uuid, name, submission_id=1):
    metadata, _ = server.submissions[submission_id]
    root_uuid = metadata['meta/rootUuid']
    meta = (
        f'<instanceID>uuid:{uuid}</instanceID><rootUuid>{root_uuid}</rootUuid>'
        f'<deprecatedID>uuid:{metadata["_uuid"]}</deprecatedID>'
    )
    xml = _xml(uuid, 'v3').replace('Zoé', name)
    xml = xml.replace(f'<instanceID>uuid:{uuid}</instanceID>', meta)
    server.add_submission(submission_id, uuid, xml, **{'meta/rootUuid': root_uuid})


def _fail_after_first_request(destination_server, status_code):
    receive = destination_server._receive

    def _receive(request):
        response = receive(request)
        if request.method == 'POST':
            # Only some requests are sent again, see `ApiClient`
            attempts = 6 if status_code == 504 else 1
            destination_server.failures = [httpx.Response(status_code)] * attempts
            destination_server._receive = receive
        return response

    destination_server._receive = _receive


def _form(*photos, public_key=None):
    return {
        'survey': [
            {'type': 'text', 'name': 'name', '$autoname': 'name'},
            *({'type': 'image', 'name': p, '$autoname': p} for p in photos),
        ],
        'settings': (
            {'public_key': public_key, 'submission_url': f'{KC_URL}/submission'}
            if public_key
            else {}
        ),
    }


def _get_project_file(uid, file_type, filename):
    return {
        'uid': uid,
        'file_type': file_type,
        'description': 'default',
        'metadata': {'filename': filename},
    }


def _get_key():
    return f'{FakeDestination.url}/{COPY_UID}'


def _get_sent(destination_server, uuid):
    return etree.fromstring(destination_server.submissions[f'uuid:{uuid}']['xml'])


def _never_called(key):
    raise AssertionError(f'The passphrase of {key.name} must not be asked for')


def _get_uploads(store):
    return [*store.directory.rglob('upload.json')]


def _pull(server, store, key_store):
    with KpiClient(server.url, 'secret', server.transport) as client:
        return pull_project(client, store, key_store)


def _pull_from(destination_server, key_store, tmp_path, form):
    """
    Download what `destination_server` received, through a server that can be read.
    """

    server = FakeKpi()
    server.versions = {destination_server.asset['deployed_version_id']: form}
    for index, submission in enumerate(destination_server.submissions.values()):
        server.add_submission(
            index + 1, 'uuid-1', submission['xml'].decode(), submission['files']
        )
    store = ProjectStore(tmp_path / 'second-storage', FakeKpi.url, ASSET_UID)
    _pull(server, store, key_store)
    return store


def _send(store, key_store, destination_server, options=None, **kwargs):
    with _connect(destination_server) as destination:
        return push_project(
            store,
            destination,
            key_store,
            _never_called,
            options or PushOptions(),
            KC_URL,
            **kwargs,
        )


def _send_to_copy(store, key_store, destination_server, **kwargs):
    with KpiClient(
        destination_server.url, 'secret', destination_server.transport
    ) as client:
        assert create_copy(store, client) == COPY_UID
    return _send(store, key_store, destination_server, **kwargs)


def _write_export(tmp_path, submissions, lost_id):
    """
    Write the same file as `recordsToZip()` of Enketo. `submissions` is
    `{folder: (XML, files, what `meta.json` adds)}`.
    """

    path = tmp_path / 'export.zip'
    meta = [{'folder': 'six', 'draft': False, 'instanceID': lost_id}]
    with zipfile.ZipFile(path, 'w') as file:
        for folder, (xml, files, detail) in submissions.items():
            root = etree.fromstring(xml)
            instance_id = root.findtext('meta/instanceID')
            meta.append(
                {'folder': folder, 'draft': False, 'instanceID': instance_id, **detail}
            )
            file.writestr(f'{folder}/submission.xml', f'<?xml version="1.0" ?>\n{xml}')
            for name, content in files.items():
                file.writestr(f'{folder}/{name}', content)
        file.writestr('meta.json', json.dumps(meta))
    return path


def _xml(uuid, version_uid, **data):
    nodes = ''.join(f'<{name}>{value}</{name}>' for name, value in data.items())
    if version_uid:
        nodes += f'<__version__>{version_uid}</__version__>'
    return (
        f'<{ASSET_UID} id="{ASSET_UID}" version="1 (2026-12-01)"><name>Zoé</name>'
        f'{nodes}<meta><instanceID>uuid:{uuid}</instanceID></meta></{ASSET_UID}>'
    )
