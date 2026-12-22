import io
from collections.abc import Callable, Iterator
from contextlib import ExitStack
from pathlib import Path
from typing import Any

import httpx
from lxml import etree

from kobo_courier.api.client import ApiClient, get_mimetype
from kobo_courier.api.constants import (
    DEFAULT_MAX_CONTENT_LENGTH,
    FATAL_ERRORS,
    OPENROSA_HEADERS,
    SUBMISSION_PATH,
    UNKNOWN_RESULT_STATUS_CODES,
)
from kobo_courier.exceptions import ApiError
from kobo_courier.xml import get_child_text, parse_xml


class OpenRosaClient(ApiClient):
    """
    Sends submissions to the OpenRosa API, like Collect and Enketo.
    """

    def __init__(self, *args: Any, **kwargs: Any):
        super().__init__(*args, **kwargs)
        self._max_content_length: int | None = None

    def is_split(self, xml: bytes, files: dict[str, Path]) -> bool:
        """
        Tell whether `submit()` needs several requests.
        """

        return len(list(self._iterate_batches(files, len(xml)))) > 1

    def submit(self, xml: bytes, files: dict[str, Path]) -> bool:
        """
        Send a submission with its files, by name, and tell whether the server
        got anything new from it.

        When the files are too large for one request, others follow with the same
        XML: the server adds their files to the submission. Sending it again is
        safe for the same reason.

        Once there are several requests, the user has to wait for the last one:
        the project would have a submission without all its files.
        """

        self.cancellation.check()
        is_new = False
        batches = list(self._iterate_batches(files, len(xml)))
        is_interruptible = len(batches) == 1
        on_read = self._notify_or_stop if is_interruptible else self._notify
        for index, batch in enumerate(batches):
            with ExitStack() as stack:
                parts = [
                    (
                        'xml_submission_file',
                        ('submission.xml', xml, 'text/xml; charset=utf-8'),
                    )
                ]
                for name, path in batch:
                    file = stack.enter_context(_TrackedFile(path, on_read))
                    parts.append((name, (name, file, get_mimetype(name))))
                try:
                    response = self._request(
                        SUBMISSION_PATH,
                        method='POST',
                        is_repeatable=True,
                        is_interruptible=is_interruptible,
                        headers=OPENROSA_HEADERS,
                        files=parts,
                    )
                except ApiError as e:
                    # Nobody knows what the server did when it does not answer
                    e.is_partial = (
                        index > 0 or e.status_code in UNKNOWN_RESULT_STATUS_CODES
                    )
                    raise
            is_new |= response.status_code == httpx.codes.CREATED
        return is_new

    def _get_error(self, response: httpx.Response) -> ApiError:
        status_code = response.status_code
        if status_code in FATAL_ERRORS:
            return ApiError(FATAL_ERRORS[status_code], status_code)
        try:
            message = get_child_text(parse_xml(response.content), 'message')
        except etree.XMLSyntaxError:
            message = None
        if message:
            return ApiError(f'The server answered: {message}', status_code)
        return super()._get_error(response)

    def _get_max_content_length(self) -> int:
        if self._max_content_length is None:
            response = self._request(
                SUBMISSION_PATH, method='HEAD', headers=OPENROSA_HEADERS
            )
            value = response.headers.get('X-OpenRosa-Accept-Content-Length', '')
            self._max_content_length = (
                int(value) if value.isdigit() else DEFAULT_MAX_CONTENT_LENGTH
            )
        return self._max_content_length

    def _iterate_batches(
        self, files: dict[str, Path], xml_size: int
    ) -> Iterator[list[tuple[str, Path]]]:
        """
        Yield the files of each request. A file larger than the limit goes alone:
        the server may accept it anyway.
        """

        batch, batch_size = [], xml_size
        for name, path in files.items():
            size = path.stat().st_size
            if batch and batch_size + size > self._get_max_content_length():
                yield batch
                batch, batch_size = [], xml_size
            batch.append((name, path))
            batch_size += size
        yield batch

    def _notify(self, size: int) -> None:
        self.on_transfer(size)

    def _notify_or_stop(self, size: int) -> None:
        # The server ignores a request that it does not get until the end
        self.cancellation.check()
        self.on_transfer(size)


class _TrackedFile(io.BufferedReader):
    """
    A file that tells how much of it is read, i.e. sent.
    """

    def __init__(self, path: Path, on_read: Callable[[int], None]):
        super().__init__(path.open('rb', buffering=0))
        self._on_read = on_read

    def read(self, size: int = -1) -> bytes:
        chunk = super().read(size)
        self._on_read(len(chunk))
        return chunk
