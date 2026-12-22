import httpx
import pytest

from kobo_courier.keys import KeyStore
from kobo_courier.services.statuses import get_pending_statuses
from kobo_courier.storage import ProjectStore
from tests.fake_destination import FakeDestination
from tests.fake_server import ASSET_UID, FakeKpi
from tests.test_push import (
    _add_submissions,
    _form,
    _get_key,
    _pull,
    _send,
    _send_to_copy,
)

APPROVED = 'validation_status_approved'
NOT_APPROVED = 'validation_status_not_approved'
ON_HOLD = 'validation_status_on_hold'


@pytest.fixture
def copied(server, store, key_store, destination_server):
    """
    A copy whose four submissions have the same statuses as the original ones.
    """

    _add_submissions(server, 4)
    for submission_id, status in ((1, APPROVED), (2, NOT_APPROVED), (3, APPROVED)):
        _set_status(server, submission_id, status)
    _pull(server, store, key_store)
    report = _send_to_copy(store, key_store, destination_server)
    assert (report.sent, report.statuses.sent, report.is_complete) == (4, 3, True)
    return report


@pytest.fixture
def destination_server():
    return FakeDestination()


@pytest.fixture
def key_store(tmp_path):
    return KeyStore(tmp_path / 'config')


@pytest.fixture
def server():
    server = FakeKpi()
    server.versions = {'v3': _form('photo_c')}
    return server


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path / 'storage', FakeKpi.url, ASSET_UID)


def test_statuses_are_copied(copied, destination_server, store, key_store):
    assert '3 validation statuses uploaded' in str(copied)
    assert destination_server.statuses == {
        'uuid:uuid-1': APPROVED,
        'uuid:uuid-2': NOT_APPROVED,
        'uuid:uuid-3': APPROVED,
    }
    # One request for each status
    assert len(destination_server.status_changes) == 2

    report = _send(store, key_store, destination_server)
    assert (report.statuses.sent, report.is_complete) == (0, True)
    assert len(destination_server.status_changes) == 2


def test_only_changes_are_sent(copied, server, store, key_store, destination_server):
    _set_status(server, 1, None)
    _set_status(server, 2, ON_HOLD)
    _pull(server, store, key_store)
    assert [e.id for e in get_pending_statuses(store, _get_key())] == [1, 2]
    destination_server.status_changes.clear()
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.statuses.sent) == (0, 2)
    assert destination_server.status_changes == [
        ('DELETE', '', 1),
        ('PATCH', ON_HOLD, 1),
    ]
    assert get_pending_statuses(store, _get_key()) == []


def test_status_changed_in_project_is_kept(
    copied, server, store, key_store, destination_server
):
    # The last one never had any from here
    destination_server.statuses |= {
        'uuid:uuid-1': ON_HOLD,
        'uuid:uuid-2': APPROVED,
        'uuid:uuid-4': NOT_APPROVED,
    }
    for submission_id, status in ((1, NOT_APPROVED), (2, APPROVED), (4, APPROVED)):
        _set_status(server, submission_id, status)
    _pull(server, store, key_store)
    destination_server.status_changes.clear()
    report = _send(store, key_store, destination_server)
    assert report.statuses.kept == {
        'uuid-1': 'on hold instead of not approved',
        'uuid-4': 'not approved instead of approved',
    }
    assert 'which keeps its own one' in str(report)
    assert (destination_server.status_changes, report.is_complete) == ([], True)
    # The second one is the same on both sides
    assert [e.id for e in get_pending_statuses(store, _get_key())] == [1, 4]


def test_account_cannot_validate(server, store, key_store, destination_server):
    _add_submissions(server, 2)
    _set_status(server, 1, APPROVED)
    _pull(server, store, key_store)
    destination_server.deploy(_form('photo_c'))
    destination_server.asset |= {
        'owner__username': 'grace',
        'effective_permissions': [
            {'codename': 'add_submissions'},
            {'codename': 'view_submissions'},
        ],
    }
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.statuses.refused, report.is_complete) == (2, 1, False)
    assert 'not allowed to validate' in str(report)
    assert destination_server.status_changes == []

    destination_server.asset['owner__username'] = 'ada'
    assert _send(store, key_store, destination_server).statuses.sent == 1


def test_failed_statuses_are_reported(
    copied, server, store, key_store, destination_server
):
    _set_status(server, 1, 'validation_status_custom')
    _set_status(server, 2, APPROVED)
    _set_status(server, 4, APPROVED)
    _pull(server, store, key_store)
    # Deleted in the project, which still has the others
    del destination_server.submissions['uuid:uuid-4']
    change_statuses = destination_server._change_statuses
    destination_server._change_statuses = lambda request: httpx.Response(500)
    report = _send(store, key_store, destination_server)
    failed = report.statuses.failed
    assert failed.keys() == {'uuid-1', 'uuid-2', 'uuid-4'}
    assert "'validation_status_custom' is unknown" in failed['uuid-1']
    assert 'error 500' in failed['uuid-2']
    assert 'does not have this submission' in failed['uuid-4']
    assert {error.root_uuid for error in report.errors} == failed.keys()
    assert not report.is_complete

    destination_server._change_statuses = change_statuses
    assert _send(store, key_store, destination_server).statuses.sent == 1
    assert destination_server.statuses['uuid:uuid-2'] == APPROVED


def test_submission_that_is_not_sent_has_no_status(
    server, store, key_store, destination_server
):
    _add_submissions(server, 2)
    _set_status(server, 1, APPROVED)
    _set_status(server, 2, APPROVED)
    _pull(server, store, key_store)
    # Another version of it, which did not come from here
    destination_server.submissions['uuid:theirs'] = {
        'xml': b'other',
        'files': {},
        'root_uuid': 'uuid:uuid-1',
    }
    report = _send_to_copy(store, key_store, destination_server)
    assert report.failed.keys() == {'uuid-1'}
    assert destination_server.statuses == {'uuid:uuid-2': APPROVED}


def _set_status(server, submission_id, status):
    server.submissions[submission_id][0]['_validation_status'] = (
        {'uid': status} if status else {}
    )
