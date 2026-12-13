import threading
from collections import deque

from kobo_courier.exceptions import StopError
from kobo_courier.services.constants import FAILURES_WINDOW_SIZE, MAX_FAILURES


class FailureCounter:
    """
    Stops a transfer when the server fails on 10 % of the last submissions.

    Before the first hundred, it takes as many failures: one or two do not stop a
    small project. Several threads can share an instance.
    """

    def __init__(self):
        self._lock = threading.Lock()
        self._results: deque[bool] = deque(maxlen=FAILURES_WINDOW_SIZE)

    def add(self, has_failed: bool) -> None:
        """
        Remember whether the server failed on a submission. Raise an error if it fails
        too often.
        """

        with self._lock:
            self._results.append(has_failed)
            failures_count, count = sum(self._results), len(self._results)
        if has_failed and failures_count >= MAX_FAILURES:
            raise StopError(
                f'The server failed on {failures_count} of the last {count} '
                'submissions, so it probably has a problem. Tell the people who manage '
                'it, or start again later'
            )
