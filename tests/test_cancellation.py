import re
import threading
import time
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest

from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.cancellation import Cancellation
from kobo_courier.exceptions import CancelledError
from kobo_courier.keys import KeyStore
from kobo_courier.services.decrypt import decrypt_project
from kobo_courier.services.pull import pull_project
from kobo_courier.storage import ProjectStore
from kobo_courier.ui.bridge import Bridge
from tests.encrypted_project import KEY_PATH, add_encrypted_submissions
from tests.fake_destination import COPY_UID, MAX_CONTENT_LENGTH, FakeDestination
from tests.fake_server import ASSET_UID, FakeKpi


class CancellingTransport(httpx.BaseTransport):
    """
    Calls `on_match` once, as soon as the server answered the request number
    `count` whose method and path match `pattern`.
    """

    def __init__(self, transport):
        self._transport = transport
        self.pattern = None
        self.count = 1
        self.on_match = None

    def handle_request(self, request):
        response = self._transport.handle_request(request)
        if self.pattern and re.search(
            self.pattern, f'{request.method} {request.url.path}'
        ):
            self.count -= 1
            if self.count == 0:
                self.on_match()
        return response


@pytest.fixture
def bridge(tmp_path, transports):
    bridge = Bridge(
        tmp_path / 'config',
        tmp_path / 'storage',
        lambda name, detail: None,
        lambda kind, filename: None,
        lambda url, token: KpiClient(url, token, transports[url]),
        lambda url, token: OpenRosaClient(url, token, transports[url]),
    )
    for name, url in (('other', FakeDestination.url), ('work', FakeKpi.url)):
        _get_data(bridge.add_account(name, url, url, 'secret'))
        bridge._servers.set_threads(url, 1)
    return bridge


@pytest.fixture
def destination_server():
    return FakeDestination()


@pytest.fixture
def server():
    server = FakeKpi()
    server.versions['v1'] = {'survey': _get_survey('photo_a', 'photo_b')}
    for submission_id in range(1, 5):
        _add_submission(server, submission_id, {'a.jpg': b'a'})
    return server


@pytest.fixture
def transports(server, destination_server):
    return {
        s.url: CancellingTransport(s.transport) for s in (server, destination_server)
    }


def test_pull(bridge, server, transports, tmp_path):
    _cancel_after(bridge, transports[server.url], 'attachments', 2)
    result = _get_data(bridge.pull(ASSET_UID))
    assert (result['isCancelled'], result['isComplete']) == (True, False)
    assert (result['downloadedCount'], result['pullDate']) == (1, None)
    (directory,) = tmp_path.glob('storage/*/*')
    assert [path.name for path in (directory / 'submissions').iterdir()] == ['uuid-1']
    assert not (directory / '.courier/staging').exists()

    # The next one carries on
    result = _get_data(bridge.pull(ASSET_UID))
    assert (result['isCancelled'], result['downloadedCount']) == (False, 4)
    pull_date = result['pullDate']
    assert datetime.fromisoformat(pull_date) <= datetime.now(UTC)
    assert server.count_requests('/attachments/') == 5

    # The date stays the one of the last download that went up to the end
    _add_submission(server, 5, {'a.jpg': b'a'})
    _cancel_after(bridge, transports[server.url], 'attachments', 1)
    result = _get_data(bridge.pull(ASSET_UID))
    assert (result['isCancelled'], result['pullDate']) == (True, pull_date)


def test_pull_before_project_is_known(bridge, server, transports):
    _cancel_after(bridge, transports[server.url], f'GET /api/v2/assets/{ASSET_UID}/$')
    result = _get_data(bridge.pull(ASSET_UID))
    assert (result['isCancelled'], result['downloadedCount']) == (True, 0)
    # Nothing is running anymore
    assert _get_data(bridge.cancel(ASSET_UID, None)) is None


def test_decrypt(server, tmp_path):
    add_encrypted_submissions(server)
    store = ProjectStore(tmp_path / 'storage', server.url, ASSET_UID)
    key_store = KeyStore(tmp_path / 'config')
    key_store.add(KEY_PATH, 'survey')
    with KpiClient(server.url, 'secret', server.transport) as client:
        pull_project(client, store, key_store)
    cancellation = Cancellation()
    with pytest.raises(CancelledError):
        decrypt_project(
            store,
            key_store,
            lambda key: None,
            lambda done, total: cancellation.request(),
            cancellation,
        )
    assert sum(entry.is_decrypted for entry in store.get_entries()) == 1


def test_push(bridge, server, destination_server, transports):
    _get_data(bridge.pull(ASSET_UID))
    _cancel_after(bridge, transports[destination_server.url], 'POST /submission', 2)
    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', {}))
    assert (result['isCancelled'], result['isComplete']) == (True, False)
    assert (result['errors'], result['errorLog']) == ([], None)
    assert (result['sentCount'], result['interruption']) == (2, None)
    log = Path(result['log']).read_text(encoding='utf-8')
    assert 'Cancelled before the end' in log
    assert result['targetUid'] == COPY_UID
    assert len(destination_server.submissions) == 2

    result = _get_data(bridge.push(ASSET_UID, 'other', COPY_UID, None, {}))
    assert result['isComplete']
    assert (result['sentCount'], result['unchangedCount']) == (2, 2)
    assert len(destination_server.submissions) == 4


def test_submission_keeps_all_its_files(bridge, server, destination_server, transports):
    """
    Once a part of a submission is sent, the rest must follow.
    """

    server.submissions.clear()
    files = {name: name.encode() * (MAX_CONTENT_LENGTH // 8) for name in FILENAMES}
    for submission_id in (1, 2):
        _add_submission(server, submission_id, files)
    _get_data(bridge.pull(ASSET_UID))
    _cancel_after(bridge, transports[destination_server.url], 'POST /submission')
    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', {}))
    assert result['isCancelled']
    (submission,) = destination_server.submissions.values()
    assert submission['files'] == files
    assert destination_server.posts_count == 2


@pytest.mark.parametrize(
    ('pattern', 'versions_count'),
    (
        ('POST /api/v2/assets/$', 0),
        # Between the change of the form and its deployment
        ('PATCH', 1),
        ('POST .*/deployment/', 1),
    ),
)
def test_copy_can_be_updated(
    bridge, server, destination_server, transports, pattern, versions_count
):
    _get_data(bridge.pull(ASSET_UID))
    _cancel_after(bridge, transports[destination_server.url], pattern)
    result = _get_data(bridge.push(ASSET_UID, 'other', None, 'Copy', {}))
    assert (result['isCancelled'], result['targetUid']) == (True, COPY_UID)
    assert len(destination_server.versions) == versions_count
    assert not destination_server.submissions
    assert result['versionsCount'] == versions_count

    result = _get_data(bridge.push(ASSET_UID, 'other', COPY_UID, None, {}))
    assert result['isComplete']
    assert len(destination_server.versions) == 1
    assert len(destination_server.submissions) == 4


def test_wait_is_interrupted(server):
    server.failures = [httpx.Response(429, headers={'Retry-After': '60'})]
    with KpiClient(server.url, 'secret', server.transport) as client:
        threading.Timer(0.2, client.cancellation.request).start()
        started_at = time.monotonic()
        with pytest.raises(CancelledError):
            client.get_username()
    assert time.monotonic() - started_at < 10


def test_postponed():
    cancellation = Cancellation()
    with cancellation.postpone():
        cancellation.request()
        cancellation.check()
        cancellation.wait(0)
    with pytest.raises(CancelledError):
        cancellation.check()


FILENAMES = ('a.jpg', 'b.jpg')


def _add_submission(server, submission_id, files):
    uuid = f'uuid-{submission_id}'
    photos = ''.join(
        f'<photo_{name[0]}>{name}</photo_{name[0]}>' for name in sorted(files)
    )
    xml = (
        f'<{ASSET_UID} id="{ASSET_UID}">{photos}<__version__>v1</__version__>'
        f'<meta><instanceID>uuid:{uuid}</instanceID></meta></{ASSET_UID}>'
    )
    server.add_submission(submission_id, uuid, xml, files)


def _cancel_after(bridge, transport, pattern, count=1):
    transport.pattern, transport.count = pattern, count
    transport.on_match = lambda: _get_data(bridge.cancel(ASSET_UID, None))


def _get_data(result):
    assert 'error' not in result, result
    return result['data']


def _get_survey(*photos):
    return [{'type': 'image', 'name': name, '$autoname': name} for name in photos]
