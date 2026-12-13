import threading
import time
from collections.abc import Iterator
from contextlib import contextmanager

from kobo_courier.exceptions import CancelledError


class Cancellation:
    """
    Lets the user stop an operation from another thread.

    The operation stops by itself, at the next point where it leaves nothing half
    done.
    """

    def __init__(self):
        self._event = threading.Event()
        self._is_postponed = False

    @property
    def is_requested(self) -> bool:
        return self._event.is_set()

    def check(self) -> None:
        """
        Raise an error if the user wants to stop.
        """

        if self.is_requested and not self._is_postponed:
            raise CancelledError('Cancelled')

    @contextmanager
    def postpone(self) -> Iterator[None]:
        """
        Finish what is inside before stopping, in all the threads.
        """

        self._is_postponed = True
        try:
            yield
        finally:
            self._is_postponed = False

    def request(self) -> None:
        self._event.set()

    def wait(self, delay: float, is_interruptible: bool = True) -> None:
        """
        Sleep for `delay` seconds, unless the user wants to stop.
        """

        if not is_interruptible or self._is_postponed:
            time.sleep(delay)
            return
        self._event.wait(delay)
        self.check()
