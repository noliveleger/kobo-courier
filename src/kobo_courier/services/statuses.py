"""
Transfer of the validation statuses.
"""

from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass, field
from itertools import batched

from kobo_courier.access import can_validate_submissions
from kobo_courier.exceptions import ApiError
from kobo_courier.services.constants import (
    FAILED_STATUSES_MESSAGE,
    KEPT_STATUSES_MESSAGE,
    SERVER_FAILURE_STATUS_CODES,
    STATUS_NAMES,
    STATUSES_BATCH_SIZE,
    STATUSES_ERROR_STATUS_CODES,
)
from kobo_courier.services.destination import Destination
from kobo_courier.services.failures import FailureCounter
from kobo_courier.storage import ProjectStore, SubmissionEntry


@dataclass
class StatusesReport:
    # Number of submissions whose status was changed in the project
    sent: int = 0
    # Why nothing could be sent
    refusal: str | None = None
    # Submissions that `refusal` is about
    refused: int = 0
    # `{submission: reason}`
    failed: dict[str, str] = field(default_factory=dict)
    # `{submission: both statuses}`, when somebody changed it in the project
    kept: dict[str, str] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        return not (self.failed or self.refusal)

    def __str__(self) -> str:
        lines = []
        if self.sent:
            lines.append(f'{self.sent} validation statuses uploaded')
        if self.refusal:
            lines.append(
                f'The validation statuses of {self.refused} submissions were not '
                f'uploaded: {self.refusal}'
            )
        for title, details in (
            (FAILED_STATUSES_MESSAGE, self.failed),
            (KEPT_STATUSES_MESSAGE, self.kept),
        ):
            if details:
                lines += ['', f'{title}:']
                lines += [f'- {name}: {why}' for name, why in sorted(details.items())]
        return '\n'.join(lines)

    def count_warnings(self) -> dict[str, int]:
        """
        Return the same as `PushReport.count_warnings()`.
        """

        warnings = {}
        if self.refusal:
            message = f'the validation statuses were not uploaded, {self.refusal}'
            warnings[message] = self.refused
        if self.kept:
            warnings[KEPT_STATUSES_MESSAGE] = len(self.kept)
        return warnings


def get_pending_statuses(
    store: ProjectStore, destination_key: str
) -> list[SubmissionEntry]:
    """
    Return the submissions whose validation status was not sent yet, or changed since.
    """

    deliveries = store.get_status_deliveries(destination_key)
    return [
        entry
        for entry in store.get_entries()
        if not entry.is_deleted
        and entry.validation_status != deliveries.get(entry.id, '')
    ]


def send_statuses(
    store: ProjectStore,
    destination: Destination,
    entries: list[SubmissionEntry],
    report: StatusesReport,
    on_sent: Callable[[int], None],
) -> None:
    """
    Give the submissions of `entries`, which the project must already have, the same
    validation status as the original ones. What goes wrong is in the report.

    A status that somebody changed in the project is kept. `on_sent` is called with
    the number of submissions that were just processed.
    """

    if not entries:
        return
    kpi = destination.kpi
    if not can_validate_submissions(destination.asset, kpi.get_username()):
        report.refusal = (
            'your account is not allowed to validate the submissions of the project'
        )
        report.refused = len(entries)
        on_sent(len(entries))
        return

    # The ids are not the ones of the original project
    summaries = destination.get_summaries({entry.root_uuid for entry in entries})
    deliveries = store.get_status_deliveries(destination.key)
    unchanged_entries = []
    # `{status: [(submission, id in the project)]}`
    changes = defaultdict(list)
    for entry in entries:
        status, summary = entry.validation_status, summaries.get(entry.root_uuid)
        if summary is None:
            report.failed[entry.folder] = 'the project does not have this submission'
        elif summary.validation_status == status:
            unchanged_entries.append(entry)
        elif summary.validation_status != deliveries.get(entry.id, ''):
            report.kept[entry.folder] = (
                f'{_get_name(summary.validation_status)} instead of {_get_name(status)}'
            )
        elif status not in STATUS_NAMES:
            # The server would remove the current one without any error
            report.failed[entry.folder] = f'the status {status!r} is unknown'
        else:
            changes[status].append((entry, summary.id))
    store.add_status_deliveries(destination.key, unchanged_entries)
    on_sent(len(entries) - sum(map(len, changes.values())))

    counter = FailureCounter()
    for status, items in sorted(changes.items()):
        for batch in batched(items, STATUSES_BATCH_SIZE):
            batch_entries = [entry for entry, _ in batch]
            has_failed = False
            try:
                kpi.update_validation_statuses(
                    destination.asset_uid, [id_ for _, id_ in batch], status
                )
            except ApiError as e:
                if e.status_code not in STATUSES_ERROR_STATUS_CODES:
                    raise
                report.failed.update((entry.folder, str(e)) for entry in batch_entries)
                has_failed = e.status_code in SERVER_FAILURE_STATUS_CODES
            else:
                store.add_status_deliveries(destination.key, batch_entries)
                report.sent += len(batch)
            on_sent(len(batch))
            counter.add(has_failed)


def _get_name(status: str) -> str:
    return STATUS_NAMES.get(status, status)
