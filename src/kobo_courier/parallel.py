import threading
import time
from collections import deque
from collections.abc import Callable, Iterable, Iterator
from concurrent.futures import FIRST_COMPLETED, Future, ThreadPoolExecutor, wait
from contextlib import contextmanager
from itertools import islice
from typing import Any

from kobo_courier.constants import (
    CHECK_INTERVAL,
    FIRST_PAUSE,
    MAX_PAUSE,
    MAX_USELESS_PAUSES,
    RECOVERY_COUNT,
)


class RequestLimiter:
    """
    Limits how many requests a server gets at the same time, whatever the number of
    threads, of clients and of projects that are transferred.

    The first to ask is the first to go, so that no project waits for another one to
    be finished.

    When the server is too busy, everybody waits for a while, then the limit is lower.
    It comes back little by little.
    """

    def __init__(self, limit: int, clock: Callable[[], float] = time.monotonic):
        # Number of requests that the server was able to answer
        self.answers_count = 0
        # Number of times that `slow_down()` gave up
        self.stops_count = 0
        self._active_count = 0
        self._clock = clock
        self._condition = threading.Condition()
        self._limit = limit
        self._pause = 0.0
        self._pause_end = 0.0
        # Answers since the last pause, or since the limit changed
        self._recent_answers_count = 0
        self._queue: deque[object] = deque()
        # `None` when the server is not slowed down
        self._reduced_limit: int | None = None
        self._slowdowns_count = 0
        self._useless_pauses_count = 0

    @property
    def current_limit(self) -> int:
        if self._reduced_limit is None:
            return self._limit
        return min(self._limit, self._reduced_limit)

    @property
    def remaining_pause(self) -> float:
        """
        Return how many seconds everybody still has to wait.
        """

        return max(0.0, self._pause_end - self._clock())

    def add_answer(self) -> None:
        """
        Tell that the server was able to answer.
        """

        with self._condition:
            self.answers_count += 1
            self._useless_pauses_count = 0
            if self._reduced_limit is None:
                return
            self._recent_answers_count += 1
            if self._recent_answers_count < RECOVERY_COUNT:
                return
            self._recent_answers_count = 0
            self._pause = 0.0
            self._reduced_limit += 1
            if self._reduced_limit >= self._limit:
                self._reduced_limit = None
            self._condition.notify_all()

    def set_limit(self, limit: int) -> None:
        """
        Change the limit. The requests in progress are not interrupted.
        """

        with self._condition:
            self._limit = limit
            self._condition.notify_all()

    @contextmanager
    def slot(self, check: Callable[[], None] | None = None) -> Iterator[int]:
        """
        Wait until a request can be sent, and give what `slow_down()` needs to know
        about it. `check` is called from time to time, and can raise an error to give
        up.
        """

        ticket = object()
        with self._condition:
            self._queue.append(ticket)
            try:
                while (
                    self._queue[0] is not ticket
                    or self._active_count >= self.current_limit
                    or self.remaining_pause
                ):
                    self._condition.wait(
                        min(CHECK_INTERVAL, self.remaining_pause or CHECK_INTERVAL)
                    )
                    if check:
                        check()
                self._active_count += 1
                slowdowns_count = self._slowdowns_count
            finally:
                self._queue.remove(ticket)
                self._condition.notify_all()
        try:
            yield slowdowns_count
        finally:
            with self._condition:
                self._active_count -= 1
                self._condition.notify_all()

    def slow_down(self, slowdowns_count: int) -> None:
        """
        Tell that the server was too busy to answer a request. `slowdowns_count` is
        what `slot()` gave for it.

        The next `slot()` waits for the end of a pause. After too many of them,
        `stops_count` changes: the requests in progress must be given up.
        """

        with self._condition:
            if slowdowns_count != self._slowdowns_count:
                # Sent before the last pause, with others that failed too
                return
            if self._useless_pauses_count >= MAX_USELESS_PAUSES:
                # What comes next may be another transfer, much later
                self.stops_count += 1
                self._pause = 0.0
                self._useless_pauses_count = 0
                self._condition.notify_all()
                return
            self._slowdowns_count += 1
            self._useless_pauses_count += 1
            self._recent_answers_count = 0
            self._reduced_limit = max(1, self.current_limit // 2)
            self._pause = min(2 * self._pause or FIRST_PAUSE, MAX_PAUSE)
            self._pause_end = self._clock() + self._pause


def map_in_threads[Item, Result](
    function: Callable[[Item], Result], items: Iterable[Item], threads: int
) -> Iterator[Result]:
    """
    Call `function` with each item, in several threads, and yield the results as
    they come.

    Only a few items are read in advance, so there may be any number of them. After
    an error no other item is started, but the ones in progress are finished before
    it is raised.
    """

    items = iter(items)
    error = None
    has_failed = threading.Event()
    skipped = object()

    def _call(item: Item) -> Any:
        # A thread may take the next item before the error below is noticed
        if has_failed.is_set():
            return skipped
        try:
            return function(item)
        except BaseException:
            has_failed.set()
            raise

    executor = ThreadPoolExecutor(threads)
    try:
        # In the order of the items
        pending: list[Future] = []
        while True:
            if error is None:
                for item in islice(items, 2 * threads - len(pending)):
                    pending.append(executor.submit(_call, item))
            if not pending:
                break
            wait(pending, return_when=FIRST_COMPLETED)
            done = [future for future in pending if future.done()]
            pending = [future for future in pending if future not in done]
            for future in done:
                if future.cancelled():
                    continue
                if future.exception() is None:
                    if future.result() is not skipped:
                        yield future.result()
                elif error is None:
                    error = future.exception()
                    for other_future in pending:
                        other_future.cancel()
    finally:
        # Also when the caller stops before the end, e.g. with Ctrl+C
        executor.shutdown(cancel_futures=True)
    if error is not None:
        raise error
