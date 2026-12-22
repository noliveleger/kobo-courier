import math
import mimetypes
import random
from collections.abc import Callable
from functools import partial
from types import TracebackType
from typing import Any, Self

import httpx

from kobo_courier import __version__
from kobo_courier.api.constants import (
    BLOCKED_MESSAGE,
    BUSY_STATUS_CODES,
    MAX_ATTEMPTS,
    MAX_ATTEMPTS_AFTER_CRASH,
    MAX_ATTEMPTS_WHEN_BUSY,
    MAX_RETRY_DELAY,
    RETRIED_STATUS_CODES,
    SAFE_METHODS,
    TOO_BUSY_MESSAGE,
)
from kobo_courier.cancellation import Cancellation
from kobo_courier.constants import APP_NAME, MAX_THREADS
from kobo_courier.exceptions import ApiError, AuthenticationError, StopError
from kobo_courier.parallel import RequestLimiter


class ApiClient:
    """
    Base of the clients of the KoboToolbox APIs.

    The requests that fail for a temporary reason are sent again, after a while.
    Several threads can share a client, and several clients can share a limiter: it
    decides how much the server has to do at the same time.

    Once the server cannot go on, see `StopError`, the client does not send anything
    anymore.
    """

    def __init__(
        self,
        url: str,
        token: str,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] | None = None,
    ):
        # To replace by the one of the operation that uses the client
        self.cancellation = Cancellation()
        # To replace by the one of the server
        self.limiter = RequestLimiter(MAX_THREADS)
        self.url = url
        # Called with the seconds left, when everybody waits for a busy server
        self.on_pause: Callable[[int], None] = lambda seconds: None
        # Called with the number of bytes of each piece of a file
        self.on_transfer: Callable[[int], None] = lambda size: None
        self._shown_pause = 0
        self._sleep = sleep
        # Why nothing can be sent anymore
        self._stop_reason: str | None = None
        self._client = httpx.Client(
            base_url=url,
            headers={
                'Authorization': f'Token {token}',
                'User-Agent': f'{APP_NAME}/{__version__}',
            },
            # An attachment may redirect to the object storage. httpx does not
            # send `Authorization` to another host
            follow_redirects=True,
            timeout=httpx.Timeout(60, connect=15),
            transport=transport,
        )

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        self._client.close()

    def _check(
        self, is_interruptible: bool, is_repeatable: bool, stops_count: int
    ) -> None:
        """
        Raise an error if a request must not be sent. `stops_count` is the one of the
        limiter when it was asked for.
        """

        # A pause may be long. What is repeatable can also be sent by another transfer
        if is_interruptible or (is_repeatable and self.limiter.remaining_pause):
            self.cancellation.check()
        if self._stop_reason is None and self.limiter.stops_count != stops_count:
            self._stop_reason = TOO_BUSY_MESSAGE
        if self._stop_reason is not None:
            raise StopError(self._stop_reason)
        self._show_pause()

    def _get_error(self, response: httpx.Response) -> ApiError:
        status_code = response.status_code
        if status_code == 401:
            return AuthenticationError('The server did not accept the API token', 401)
        if status_code in (403, 404):
            return ApiError(
                'This does not exist, or the account does not have access to it: '
                f'{response.request.url.path}',
                status_code,
            )
        if status_code == 400:
            return ApiError(
                f'The server refused the request: {response.text[:500]}', 400
            )
        return ApiError(
            f'The server answered with an error {status_code} to '
            f'{response.request.url.path}',
            status_code,
        )

    def _request(
        self,
        path: str,
        params: dict[str, Any] | None = None,
        on_response: Callable[[httpx.Response], None] | None = None,
        method: str = 'GET',
        is_repeatable: bool | None = None,
        is_interruptible: bool | None = None,
        **body: Any,
    ) -> httpx.Response:
        """
        Send a request, as many times as it takes, and return the response.

        Unless it is repeatable, a request that changes something is only sent
        again when the server did not process it, otherwise it could e.g. create
        a project twice. With `on_response`, the body of the response is left for
        it to stream.

        The user can stop it before the server gets it, if it is interruptible. By
        default, only the requests that change nothing are.

        When the server is too busy, all its requests wait. This one is only given up
        if others go well in the meantime.
        """

        if is_repeatable is None:
            is_repeatable = method in SAFE_METHODS
        if is_interruptible is None:
            is_interruptible = method in SAFE_METHODS

        limiter = self.limiter
        answers_count = limiter.answers_count
        check = partial(
            self._check, is_interruptible, is_repeatable, limiter.stops_count
        )
        attempt = busy_attempts = 0
        while True:
            retry_after = None
            check()
            try:
                with limiter.slot(check) as slowdowns_count:
                    self._show_pause()
                    with self._client.stream(
                        method, path, params=params, **body
                    ) as response:
                        if response.is_success and on_response:
                            on_response(response)
                        else:
                            response.read()
                if _is_blocked(response):
                    self._stop_reason = BLOCKED_MESSAGE.format(response.status_code)
                    raise StopError(self._stop_reason)
                if response.status_code in BUSY_STATUS_CODES:
                    error = self._get_error(response)
                    busy_attempts += 1
                    has_others = limiter.answers_count != answers_count
                    if not is_repeatable:
                        raise error
                    limiter.slow_down(slowdowns_count)
                    if busy_attempts >= MAX_ATTEMPTS_WHEN_BUSY and has_others:
                        raise error
                    continue
                limiter.add_answer()
                if response.is_success:
                    return response
                error = self._get_error(response)
                if response.status_code not in (
                    RETRIED_STATUS_CODES if is_repeatable else {429}
                ):
                    raise error
                retry_after = response.headers.get('Retry-After')
            except httpx.TransportError as e:
                error = ApiError(f'{self._client.base_url.host} cannot be reached: {e}')
                if not is_repeatable and not isinstance(e, httpx.ConnectError):
                    raise error from e

            attempt += 1
            max_attempts = (
                MAX_ATTEMPTS_AFTER_CRASH if error.status_code == 500 else MAX_ATTEMPTS
            )
            if attempt >= max_attempts:
                raise error
            self._wait(_get_retry_delay(attempt, retry_after), is_interruptible)

    def _show_pause(self) -> None:
        # Otherwise 60.00000000000001 seconds would be 61
        seconds = math.ceil(round(self.limiter.remaining_pause, 3))
        # Several threads may wait
        if seconds != self._shown_pause:
            self._shown_pause = seconds
            self.on_pause(seconds)

    def _wait(self, delay: float, is_interruptible: bool = True) -> None:
        if self._sleep is None:
            self.cancellation.wait(delay, is_interruptible)
            return
        self._sleep(delay)
        if is_interruptible:
            self.cancellation.check()


def get_mimetype(filename: str) -> str:
    return mimetypes.guess_type(filename)[0] or 'application/octet-stream'


def _get_retry_delay(attempt: int, retry_after: str | None) -> float:
    if retry_after and retry_after.isdigit():
        return min(int(retry_after), MAX_RETRY_DELAY)
    # Spread the retries of several clients
    return min(2**attempt, MAX_RETRY_DELAY) * random.uniform(0.5, 1)


def _is_blocked(response: httpx.Response) -> bool:
    """
    Tell whether the firewall of the server answered, because of too many requests.

    The limit of requests of the public servers may answer 400, with a page. KPI and
    the OpenRosa API explain their own errors in another format.
    """

    is_page = 'html' in response.headers.get('Content-Type', '')
    return response.status_code == 503 or (response.status_code == 400 and is_page)
