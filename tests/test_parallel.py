import threading
import time
from concurrent.futures import ThreadPoolExecutor

import httpx
import pytest

from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.cancellation import Cancellation
from kobo_courier.constants import DEFAULT_THREADS
from kobo_courier.exceptions import CancelledError, StopError
from kobo_courier.keys import KeyStore
from kobo_courier.parallel import RequestLimiter
from kobo_courier.services.failures import FailureCounter
from kobo_courier.services.pull import pull_project
from kobo_courier.storage import ProjectStore
from kobo_courier.ui.bridge import Bridge
from tests.fake_server import ASSET_UID, FakeKpi


class CountingTransport(httpx.BaseTransport):
    """
    Remembers how many requests were in progress at the same time.
    """

    def __init__(self, transport):
        self._lock = threading.Lock()
        self._transport = transport
        self.count = 0
        self.max_count = 0

    def handle_request(self, request):
        with self._lock:
            self.count += 1
            self.max_count = max(self.max_count, self.count)
        time.sleep(0.01)
        try:
            return self._transport.handle_request(request)
        finally:
            with self._lock:
                self.count -= 1


class Clock:
    now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return Clock()


@pytest.fixture
def limiter(clock, monkeypatch):
    """
    With the real pauses, but a clock that goes faster.
    """

    monkeypatch.setattr('kobo_courier.parallel.FIRST_PAUSE', 30)
    return RequestLimiter(8, clock)


@pytest.fixture
def server():
    return FakeKpi()


@pytest.fixture
def transport(server):
    return CountingTransport(server.transport)


def test_download_respects_limit(server, transport, tmp_path):
    """
    The lists and the files are downloaded by different threads.
    """

    for submission_id in range(1, 201):
        uuid = f'uuid-{submission_id}'
        xml = f'<data><meta><instanceID>uuid:{uuid}</instanceID></meta></data>'
        server.add_submission(submission_id, uuid, xml, {'a.jpg': b'a'})
    store = ProjectStore(tmp_path / 'storage', server.url, ASSET_UID)
    with KpiClient(server.url, 'secret', transport) as client:
        client.limiter = RequestLimiter(2)
        report = pull_project(client, store, KeyStore(tmp_path / 'config'), threads=2)
    assert report.created == 200
    assert transport.max_count == 2


def test_transfers_of_window_share_limit(server, transport, tmp_path):
    bridge = Bridge(
        tmp_path / 'config',
        tmp_path / 'storage',
        lambda name, detail: None,
        lambda kind, filename: None,
        lambda url, token: KpiClient(url, token, transport),
        lambda url, token: OpenRosaClient(url, token, transport),
    )
    for name in ('first', 'second'):
        result = bridge.add_account(name, server.url, server.url, 'secret')
        assert 'error' not in result
    clients = [
        bridge._get_client(account, Cancellation())
        for account in bridge._accounts.get_all()
    ]

    def _get_max_count():
        transport.max_count = 0
        with ThreadPoolExecutor(16) as executor:
            for index in range(48):
                executor.submit(clients[index % 2].get_username)
        return transport.max_count

    assert _get_max_count() == DEFAULT_THREADS
    # It also applies to what is in progress
    bridge.set_threads(server.url, 5)
    assert _get_max_count() == 5
    bridge.set_threads(server.url, 1)
    assert _get_max_count() == 1


def test_first_to_ask_is_first_to_go():
    limiter = RequestLimiter(1)
    order = []

    def _send(name):
        with limiter.slot():
            order.append(name)

    with limiter.slot():
        threads = [threading.Thread(target=_send, args=(name,)) for name in range(8)]
        for index, thread in enumerate(threads, start=1):
            thread.start()
            while len(limiter._queue) < index:
                time.sleep(0.001)
    # This one was not waiting
    _send('last')
    for thread in threads:
        thread.join()
    assert order == [*range(8), 'last']


def test_wait_for_slot_is_interrupted():
    limiter, cancellation = RequestLimiter(1), Cancellation()
    with limiter.slot():
        threading.Timer(0.1, cancellation.request).start()
        with pytest.raises(CancelledError), limiter.slot(cancellation.check):
            pass
    # It left its place
    with limiter.slot():
        pass


def test_busy_server_is_slowed_down(limiter, clock):
    with limiter.slot() as first, limiter.slot() as second:
        pass
    # Both fail together, which counts once
    limiter.slow_down(first)
    limiter.slow_down(second)
    assert (limiter.current_limit, limiter.remaining_pause) == (4, 30)
    expected_values = [(2, 60), (1, 120), (1, 240), (1, 300)]
    for limit, pause in expected_values:
        clock.now += limiter.remaining_pause
        with limiter.slot() as slowdowns_count:
            pass
        limiter.slow_down(slowdowns_count)
        assert (limiter.current_limit, limiter.remaining_pause) == (limit, pause)
    assert limiter.stops_count == 0
    clock.now += 300
    with limiter.slot() as slowdowns_count:
        pass
    limiter.slow_down(slowdowns_count)
    assert (limiter.stops_count, limiter.remaining_pause) == (1, 0)


def test_server_recovers(limiter, clock):
    limiter.slow_down(0)
    for limit in (4, 5, 6, 7, 8):
        assert limiter.current_limit == limit
        for _ in range(49):
            limiter.add_answer()
        assert limiter.current_limit == limit
        limiter.add_answer()
    # The next pause is a first one again
    clock.now += 30
    limiter.slow_down(1)
    assert limiter.remaining_pause == 30
    # The setting only raises the limit once the server is well
    limiter.set_limit(32)
    assert limiter.current_limit == 4
    limiter.set_limit(2)
    assert limiter.current_limit == 2


def test_answers_prevent_stop(limiter, clock):
    for slowdowns_count in range(20):
        limiter.slow_down(slowdowns_count)
        clock.now += 300
        limiter.add_answer()
    assert limiter.stops_count == 0


def test_pause_is_shared_shown_and_cancelled(server, monkeypatch):
    monkeypatch.setattr('kobo_courier.parallel.FIRST_PAUSE', 60)
    server.failures = [httpx.Response(502)]
    limiter = RequestLimiter(4)
    cancellation = Cancellation()
    pauses = []

    def _get_username(_):
        with KpiClient(server.url, 'secret', server.transport) as client:
            client.cancellation, client.limiter = cancellation, limiter
            client.on_pause = pauses.append
            with pytest.raises(CancelledError):
                client.get_username()

    started_at = time.monotonic()
    with ThreadPoolExecutor(4) as executor:
        first = executor.submit(_get_username, None)
        while not limiter.remaining_pause:
            time.sleep(0.001)
        others = [executor.submit(_get_username, None) for _ in range(3)]
        threading.Timer(0.5, cancellation.request).start()
        for future in (first, *others):
            future.result()
    assert time.monotonic() - started_at < 10
    # The others did not send anything
    assert len(server.requests) == 1
    assert 58 <= min(pauses) <= max(pauses) == 60


def test_shown_pause_is_not_longer(server, limiter, clock, monkeypatch):
    """
    With this clock, a minute is 60.00000000000001 seconds.
    """

    monkeypatch.setattr('kobo_courier.parallel.FIRST_PAUSE', 60)
    clock.now = 4.4
    limiter.slow_down(0)
    pauses = []
    with KpiClient(server.url, 'secret', server.transport) as client:
        client.limiter, client.on_pause = limiter, pauses.append
        client._show_pause()
    assert pauses == [60]


def test_pause_ends(server):
    server.failures = [httpx.Response(502), httpx.Response(504)]
    pauses = []
    with KpiClient(server.url, 'secret', server.transport) as client:
        client.on_pause = pauses.append
        assert client.get_username() == 'ada'
    assert (pauses[0], pauses[-1]) == (1, 0)


def test_nothing_is_sent_after_firewall_blocks(server):
    server.failures = [httpx.Response(503)]
    with KpiClient(server.url, 'secret', server.transport) as client:
        for _ in range(3):
            with pytest.raises(StopError, match='error 503'):
                client.get_username()
    assert len(server.requests) == 1


def test_other_transfers_stop_with_first_one(server):
    """
    A server that does not answer anymore is not asked again by each of them.
    """

    server.failures = [httpx.Response(504)] * 100
    limiter = RequestLimiter(4)

    def _get_username(_):
        with KpiClient(server.url, 'secret', server.transport) as client:
            client.limiter = limiter
            with pytest.raises(StopError, match='too busy'):
                client.get_username()

    with ThreadPoolExecutor(4) as executor:
        list(executor.map(_get_username, range(4)))
    assert limiter.stops_count == 1
    assert len(server.requests) <= 12
    # The next one starts from scratch
    server.failures = [httpx.Response(504)]
    with KpiClient(server.url, 'secret', server.transport) as client:
        client.limiter = limiter
        assert client.get_username() == 'ada'


def test_failure_counter():
    counter = FailureCounter()
    for _ in range(9):
        counter.add(True)
    with pytest.raises(StopError, match='10 of the last 10 '):
        counter.add(True)

    counter = FailureCounter()
    # 9 % forever is fine
    for index in range(1000):
        counter.add(index % 100 < 9)
    for _ in range(100):
        counter.add(False)
    for _ in range(9):
        counter.add(True)
    with pytest.raises(StopError, match='10 of the last 100 '):
        counter.add(True)
