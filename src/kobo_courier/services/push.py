import threading
import unicodedata
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import NamedTuple

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from kobo_courier.access import can_edit_submissions, can_view_submissions
from kobo_courier.api.kpi import KpiClient
from kobo_courier.constants import DEFAULT_THREADS, SUBMISSION_FILENAME
from kobo_courier.crypto import (
    Envelope,
    SignatureStatus,
    encrypt_submission,
    load_public_key,
    normalize_public_key,
)
from kobo_courier.enketo import EnketoExport
from kobo_courier.exceptions import (
    ApiError,
    CancelledError,
    ConfidentialityError,
    CourierError,
    DecryptionError,
    ServerFailureError,
    SubmissionError,
)
from kobo_courier.form import get_structure
from kobo_courier.keys import KeyStore, RegisteredKey
from kobo_courier.parallel import map_in_threads
from kobo_courier.paths import make_private_dir
from kobo_courier.services.constants import (
    ADDED_PROJECT_FILES_MESSAGE,
    CARRY_ON_MESSAGE,
    DISABLED_REFUSAL,
    DRAFTS_MESSAGE,
    DROPPED_FILES_MESSAGE,
    EDITED_DELETED_MESSAGE,
    EDITED_ENCRYPTED_MESSAGE,
    EDITED_HIDDEN_MESSAGE,
    EDITED_MESSAGE,
    EDITED_REFUSED_MESSAGE,
    EDITED_TWICE_MESSAGE,
    ERROR_MESSAGES,
    FAILED_PROJECT_FILES_MESSAGE,
    FORCED_VERSION_MESSAGE,
    LOST_HISTORY_MESSAGE,
    LOST_SUBMISSIONS_MESSAGE,
    MAX_SHOWN_FILES,
    MISSING_FILES_MESSAGE,
    MISSING_PROJECT_FILES_MESSAGE,
    NOT_ALL_FILES_MESSAGE,
    OTHER_VERSION_MESSAGE,
    PAIRED_DATA_MESSAGE,
    PROJECT_FILE_ERROR_STATUS_CODES,
    PROJECT_FILES_MESSAGES,
    REPLACED_STATUS_CODES,
    SERVER_FAILURE_STATUS_CODES,
    SUBMISSION_ERROR_STATUS_CODES,
    UNCHECKED_FILES_MESSAGE,
    UNKNOWN_ROOT_UUID_MESSAGE,
    UNVERIFIED_SIGNATURE_MESSAGE,
)
from kobo_courier.services.decrypt import (
    MissingKeyError,
    decrypt_folder,
    get_registered_keys,
)
from kobo_courier.services.destination import (
    Destination,
    get_dropped_files,
    match_versions,
)
from kobo_courier.services.encrypt import get_settings
from kobo_courier.services.failures import FailureCounter
from kobo_courier.services.keys import check_key_change
from kobo_courier.services.statuses import (
    StatusesReport,
    get_pending_statuses,
    send_statuses,
)
from kobo_courier.services.supplements import (
    SupplementSender,
    SupplementsReport,
    get_pending_supplements,
)
from kobo_courier.storage import ProjectStore, SubmissionEntry
from kobo_courier.submission import OutgoingSubmission, SubmissionXml


@dataclass(frozen=True)
class PushOptions:
    # Send data that was encrypted to a project that is not
    can_send_decrypted: bool = False
    # Send the submissions that were not finalized in Enketo
    can_send_drafts: bool = False
    # Send the transcripts, the translations and the analysis, which is slower
    can_send_supplements: bool = False


class PushError(NamedTuple):
    """
    What went wrong with a submission.
    """

    # Or its name in the report, if it cannot be read
    root_uuid: str
    message: str
    # What is only about this submission
    details: str = ''

    def __str__(self) -> str:
        return f'{self.message}: {self.details}' if self.details else self.message


@dataclass
class PushReport:
    sent: int = 0
    # The project had them already, but they were edited since
    updated: int = 0
    unchanged: int = 0
    # Deleted from the original server, so left out
    deleted: int = 0
    # Not finalized in Enketo, so left out
    drafts: int = 0
    copied_versions: int = 0
    statuses: StatusesReport = field(default_factory=StatusesReport)
    # What was added to the submissions after they were collected
    supplements: SupplementsReport = field(default_factory=SupplementsReport)
    # `{name: reason}`
    failed: dict[str, str] = field(default_factory=dict)
    # `{message: names}`
    warnings: dict[str, list[str]] = field(default_factory=dict)
    # `(name, message, details)` of the warnings that are errors
    losses: list[tuple[str, str, str]] = field(default_factory=list)
    # `{name: root uuid}`
    root_uuids: dict[str, str] = field(default_factory=dict)
    # Error that stopped everything
    interruption: str | None = None
    # The user stopped it
    is_cancelled: bool = False

    def __str__(self) -> str:
        lines = [
            f'{self.sent} submissions uploaded',
            f'{self.unchanged} submissions already there',
            f'{len(self.failed)} submissions could not be uploaded',
        ]
        if self.copied_versions:
            lines.insert(0, f'{self.copied_versions} versions of the form deployed')
        if self.updated:
            lines.insert(-2, f'{self.updated} edited submissions updated')
        if self.deleted:
            lines.append(
                f'{self.deleted} left out because they were deleted from the server'
            )
        if self.drafts:
            lines.append(
                f'{self.drafts} left out because they are drafts. Finalize them in '
                'Enketo, then export them again, or choose to upload them as they are'
            )
        if self.interruption:
            lines += [
                '',
                f'Stopped before the end. {self.interruption}',
                CARRY_ON_MESSAGE,
            ]
        elif self.is_cancelled:
            lines += ['', 'Cancelled before the end', CARRY_ON_MESSAGE]
        if self.failed:
            lines += ['', 'Not uploaded:']
            lines += [f'- {name}: {why}' for name, why in sorted(self.failed.items())]
        for message, names in sorted(self.warnings.items()):
            lines += ['', f'{message}:', *(f'- {name}' for name in sorted(names))]
        for part in (self.statuses, self.supplements):
            if text := str(part).strip():
                lines += ['', text]
        return '\n'.join(lines)

    @property
    def errors(self) -> list[PushError]:
        """
        Return everything that was not sent, or that was lost. A submission may have
        several errors.
        """

        errors = [
            *((name, reason, '') for name, reason in self.failed.items()),
            *self.losses,
            *((name, reason, '') for name, reason in self.statuses.failed.items()),
            *(
                (name, reason, '')
                for name, reasons in self.supplements.failed.items()
                for reason in reasons
            ),
        ]
        return sorted(
            PushError(self.root_uuids.get(name, name), message, details)
            for name, message, details in errors
        )

    @property
    def is_complete(self) -> bool:
        return not (
            self.errors
            or self.interruption
            or self.is_cancelled
            or not self.statuses.is_complete
            or not self.supplements.is_complete
        )

    def count_errors(self) -> list[tuple[str, int]]:
        """
        Return each error with its number of submissions, the most frequent first.
        """

        # The server may quote the uuid, which would make each error unique
        errors = {
            (error.root_uuid, error.message.replace(error.root_uuid, '…'))
            for error in self.errors
        }
        counts = Counter(message for _, message in errors)
        return sorted(counts.items(), key=lambda item: (-item[1], item[0]))

    def count_warnings(self) -> dict[str, int]:
        """
        Return what else the user has to know, with its number of submissions, or 0 if
        it is about something else.
        """

        warnings = {}
        for message, names in sorted(self.warnings.items()):
            if message in ERROR_MESSAGES:
                continue
            if message not in PROJECT_FILES_MESSAGES:
                warnings[message] = len(names)
                continue
            shown_names = ', '.join(sorted(names)[:MAX_SHOWN_FILES])
            others_count = len(names) - MAX_SHOWN_FILES
            others = f' and {others_count} more' if others_count > 0 else ''
            warnings[f'{message}: {shown_names}{others}'] = 0
        return (
            warnings
            | self.statuses.count_warnings()
            | self.supplements.count_warnings()
        )

    def warn(self, message: str, name: str, details: str = '') -> None:
        self.warnings.setdefault(message, []).append(
            f'{name}: {details}' if details else name
        )
        if message in ERROR_MESSAGES:
            self.losses.append((name, message, details))


def check_final_key(
    store: ProjectStore,
    destination: Destination,
    key_store: KeyStore,
    public_key: str | None,
    missing_versions: list[dict],
) -> None:
    """
    Raise an error if the submissions would be encrypted with a key that replaced a
    registered one, in the project that receives them or, when its form comes from
    there, in the one that sends them.
    """

    check_key_change(key_store, destination.key, destination.name, public_key)
    if missing_versions:
        name = store.get_project()['name']
        check_key_change(key_store, store.key, name, public_key)


def check_source_key(store: ProjectStore, key_store: KeyStore) -> None:
    """
    Raise an error if a new copy of the project would get a key that replaced a
    registered one.
    """

    public_key = get_settings(store.get_versions()[0]).get('public_key')
    check_key_change(
        key_store,
        store.key,
        store.get_project()['name'],
        normalize_public_key(public_key) if public_key else None,
    )


def create_copy(
    store: ProjectStore,
    client: KpiClient,
    name: str | None = None,
    on_progress: Callable[[int, int], None] | None = None,
    threads: int = DEFAULT_THREADS,
) -> str:
    """
    Create a project that will receive the form and the submissions of `store`,
    and return its uid.

    It holds the files that the form and the map use, but `push_project()` deploys
    the versions of the form.
    """

    project = store.get_project()
    store.initialize()
    client.cancellation.check()
    asset_uid = client.create_project(name or project['name'], project['settings'])
    store.add_copy(f'{client.url}/{asset_uid}')
    files = [item for item in store.get_project_files().items() if _is_available(*item)]

    def _upload(item: tuple[Path, dict]) -> None:
        path, file = item
        try:
            client.upload_project_file(asset_uid, file, path)
        except ApiError as e:
            if e.status_code not in PROJECT_FILE_ERROR_STATUS_CODES:
                raise
            # `push_project()` tries again

    # Better before the first deployment, so the user cannot stop it
    results = map_in_threads(_upload, files, threads)
    for done, _ in enumerate(results, start=1):
        if on_progress:
            on_progress(done, len(files))
    return asset_uid


def get_final_public_key(
    store: ProjectStore, destination: Destination, missing_versions: list[dict]
) -> str | None:
    """
    Return the key that the submissions will be encrypted with, if any: the one of
    the last version that the project gets, or else the one of its form.
    """

    if not missing_versions:
        return destination.get_public_key()
    final_settings = get_settings({'content': missing_versions[-1]['content']})
    return normalize_public_key(final_settings.get('public_key') or '') or None


def get_missing_versions(store: ProjectStore, destination: Destination) -> list[dict]:
    """
    Return the versions of the form that have to be deployed, oldest first.

    There are none in a project that was not created by `create_copy()`: its form
    belongs to somebody else.
    """

    if not store.is_copy(destination.key):
        return []

    copied_versions = store.get_copied_versions(destination.key)
    versions = [v for v in reversed(store.get_versions())]
    missing_versions = [v for v in versions if v['uid'] not in copied_versions]
    if not missing_versions or not destination.is_deployed:
        return missing_versions

    deployed_uid = destination.deployed_version_uid
    if deployed_uid not in copied_versions.values() and get_structure(
        destination.get_content(deployed_uid)
    ) == get_structure(missing_versions[0]['content']):
        # The last attempt was interrupted before the server answered
        store.add_copied_version(
            destination.key, missing_versions[0]['uid'], deployed_uid
        )
        copied_versions[missing_versions.pop(0)['uid']] = deployed_uid

    if not missing_versions:
        return missing_versions
    last_copies = [
        copied_versions[v['uid']] for v in versions if v['uid'] in copied_versions
    ]
    # The last attempt may have changed the form, then failed to deploy it
    is_draft_ours = destination.asset['version_id'] == deployed_uid or get_structure(
        destination.asset['content']
    ) == get_structure(missing_versions[0]['content'])
    if last_copies[-1:] != [deployed_uid] or not is_draft_ours:
        raise CourierError(
            f'The form of {destination.name!r} was changed there, so the new versions '
            'of the original one cannot be deployed over it'
        )
    return missing_versions


def get_pending_entries(
    store: ProjectStore, destination_key: str
) -> list[SubmissionEntry]:
    """
    Return the submissions that were not sent yet.
    """

    deliveries = store.get_deliveries(destination_key)
    return [
        entry
        for entry in store.get_entries()
        if not entry.is_deleted and deliveries.get(entry.id) != entry.uuid
    ]


def push_export(
    store: ProjectStore,
    export: EnketoExport,
    destination: Destination,
    key_store: KeyStore,
    get_passphrase: Callable[[RegisteredKey], str],
    options: PushOptions,
    on_progress: Callable[[int, int], None] | None = None,
    threads: int = DEFAULT_THREADS,
) -> PushReport:
    """
    Send the submissions that Enketo exported from a browser. `store` is the one of
    the project that receives them, which may not be downloaded.
    """

    destination.check_can_receive()
    submissions = list(export.submissions)
    if options.can_send_drafts:
        submissions += export.drafts
    has_encrypted_submissions = any(s.is_encrypted for s in submissions)
    public_key = destination.get_public_key()
    check_key_change(key_store, destination.key, destination.name, public_key)
    private_keys = []
    if has_encrypted_submissions:
        private_keys = _load_destination_keys(destination, key_store, get_passphrase)

    sender = _Sender(store, destination, public_key, private_keys, options)
    sender.check_confidentiality(has_encrypted_submissions)
    report = sender.report
    report.root_uuids = export.root_uuids
    if not options.can_send_drafts:
        report.drafts = len(export.drafts)
    for name in export.lost:
        report.warn(LOST_SUBMISSIONS_MESSAGE, name)
    sender.version_uids = {uid: uid for uid in destination.get_version_uids()}

    total = len(submissions)
    if on_progress:
        on_progress(0, total)
    counter = FailureCounter()

    def _send_submission(submission: OutgoingSubmission) -> None:
        sender.send(submission)
        counter.add(submission.name in sender.server_failures)

    try:
        results = map_in_threads(_send_submission, submissions, threads)
        for done, _ in enumerate(results, start=1):
            if on_progress:
                on_progress(done, total)
    except ApiError as e:
        report.interruption = str(e)
    except CancelledError:
        report.is_cancelled = True
    return report


def push_project(
    store: ProjectStore,
    destination: Destination,
    key_store: KeyStore,
    get_passphrase: Callable[[RegisteredKey], str],
    options: PushOptions,
    openrosa_url: str,
    on_progress: Callable[[int, int], None] | None = None,
    threads: int = DEFAULT_THREADS,
) -> PushReport:
    """
    Send the downloaded submissions to another project, except the ones that it
    already got from here.

    When the project is a copy, it first gets the versions of the form that it
    does not have, oldest first. The submissions that were edited since they were
    sent replace the previous ones, unless they were edited there too. When the project
    got some from another computer or another tool, it is read to recognize them, see
    `_match_project()`. Each submission
    is sent as late as possible, but while the server still accepts its files, see
    `_get_version_to_wait_for()`.

    The validation statuses, the transcripts, the translations and the analysis come
    last, also for the submissions that the project had already.
    """

    store.clear_staging_dirs()
    entries = store.get_entries()
    if destination.key == store.key:
        raise CourierError('These submissions come from this project')

    destination.check_can_receive(store.is_copy(destination.key))
    missing_versions = get_missing_versions(store, destination)
    public_key = get_final_public_key(store, destination, missing_versions)
    check_final_key(store, destination, key_store, public_key, missing_versions)

    deliveries = store.get_deliveries(destination.key)
    pending_entries = get_pending_entries(store, destination.key)
    private_keys = []
    if any(e.is_encrypted and not e.is_decrypted for e in pending_entries):
        private_keys = [
            key_store.load(key, get_passphrase)
            for key in get_registered_keys(store, key_store)
        ]
    sender = _Sender(store, destination, public_key or None, private_keys, options)
    sender.check_confidentiality(any(entry.is_encrypted for entry in pending_entries))
    report = sender.report
    report.root_uuids = {entry.folder: entry.root_uuid for entry in entries}
    if public_key:
        key_store.link(public_key, destination.key, destination.name)
    if missing_versions:
        for file in store.get_project().get('files') or []:
            if file['file_type'] == 'paired_data':
                report.warn(PAIRED_DATA_MESSAGE, file['metadata']['filename'])
        for path, file in store.get_project_files().items():
            if not _is_available(path, file):
                report.warn(MISSING_PROJECT_FILES_MESSAGE, file['metadata']['filename'])
    report.deleted = sum(entry.is_deleted for entry in entries)
    report.unchanged = len(entries) - report.deleted - len(pending_entries)

    # `{uid of the version to deploy before: submissions}`, `None` for no version
    steps: dict[str | None, list[SubmissionEntry]] = {}
    # If the server always fails on some of them, the others must not wait behind
    failures = store.get_failures(destination.key)
    pending_entries.sort(key=lambda entry: entry.id in failures)
    replaced_uuids, existing_ids = _match_project(
        store, destination, pending_entries, deliveries, bool(public_key), report
    )
    for entry in pending_entries:
        if entry.folder in report.failed or (
            entry.id in deliveries and entry.id not in replaced_uuids
        ):
            continue
        try:
            version_uid = _get_version_to_wait_for(
                store, destination, entry, missing_versions, bool(public_key)
            )
        except (OSError, SubmissionError) as e:
            report.failed[entry.folder] = _describe_local_error(e)
            continue
        steps.setdefault(version_uid, []).append(entry)

    available_ids = set(deliveries)
    counter = FailureCounter()

    def _send_entry(entry: SubmissionEntry) -> None:
        try:
            if entry.id in existing_ids and sender.has_files(
                entry.root_uuid, _get_file_names(store, entry)
            ):
                # Sent from elsewhere. Otherwise, the server adds the files it lacks
                sender.add_unchanged()
                if not entry.missing_files:
                    store.add_delivery(destination.key, entry, entry.uuid)
                available_ids.add(entry.id)
                counter.add(False)
                return
            submission = _get_outgoing_submission(store, entry, sender)
        except (OSError, DecryptionError, SubmissionError) as e:
            report.failed[entry.folder] = _describe_local_error(e)
            counter.add(False)
            return
        if replaced_uuid := replaced_uuids.get(entry.id):
            # Before the request: its answer may never come
            store.add_edit(destination.key, entry, replaced_uuid)
            submission = replace(submission, replaced_uuid=replaced_uuid)
        uuid = sender.send(submission)
        if uuid:
            store.add_delivery(destination.key, entry, uuid)
            if uuid != entry.uuid:
                report.failed[entry.folder] = EDITED_MESSAGE
        available_ids.add(entry.id)
        has_failed = entry.folder in sender.server_failures
        if has_failed:
            store.add_failure(destination.key, entry)
        counter.add(has_failed)

    def _add_done(count: int = 1) -> None:
        nonlocal done
        done += count
        if on_progress:
            on_progress(done, total)

    def _get_available(entries: list[SubmissionEntry]) -> list[SubmissionEntry]:
        return [
            entry
            for entry in entries
            if entry.id in available_ids and entry.folder not in report.failed
        ]

    status_entries = get_pending_statuses(store, destination.key)
    supplement_entries = get_pending_supplements(store, destination.key)
    supplement_entries.sort(key=lambda entry: entry.id in failures)
    if options.can_send_supplements:
        supplement_sender = SupplementSender(store, destination)
        report.supplements = supplement_sender.report
    else:
        supplement_sender = None
        if supplement_entries:
            report.supplements.refusal = DISABLED_REFUSAL
            report.supplements.refused = len(supplement_entries)
        supplement_entries = []
    total = sum(map(len, [*steps.values(), status_entries, supplement_entries]))
    done = 0
    _add_done(0)
    try:
        if store.is_copy(destination.key):
            _add_project_files(store, destination, report, threads, missing_versions)
        for version in [None, *missing_versions]:
            if version:
                cancellation = destination.kpi.cancellation
                cancellation.check()
                with cancellation.postpone():
                    _copy_version(store, destination, version, openrosa_url)
                report.copied_versions += 1
            step_entries = steps.get(version and version['uid'], [])
            if step_entries:
                sender.version_uids = match_versions(store, destination)
            for _ in map_in_threads(_send_entry, step_entries, threads):
                _add_done()
        available_entries = _get_available(status_entries)
        # The others were counted in the total, but are left out
        _add_done(len(status_entries) - len(available_entries))
        send_statuses(store, destination, available_entries, report.statuses, _add_done)
        available_entries = _get_available(supplement_entries)
        _add_done(len(supplement_entries) - len(available_entries))
        if supplement_sender and supplement_sender.prepare(
            available_entries, bool(public_key)
        ):
            for _ in map_in_threads(supplement_sender.send, available_entries, threads):
                _add_done()
        else:
            _add_done(len(available_entries))
    except ApiError as e:
        report.interruption = str(e)
    except CancelledError:
        report.is_cancelled = True
    return report


def write_push_report(
    store: ProjectStore, report: PushReport, name: str | None = None
) -> tuple[Path, Path | None]:
    """
    Save a report, and return the paths that `ProjectStore.write_report()` does.
    """

    errors = [(error.root_uuid, str(error)) for error in report.errors]
    return store.write_report('upload', str(report), name, errors)


class _Sender:
    """
    Adapts submissions to a project, and sends them. Several threads can share it.
    """

    def __init__(
        self,
        store: ProjectStore,
        destination: Destination,
        public_key: str | None,
        private_keys: list[RSAPrivateKey],
        options: PushOptions,
    ):
        self.report = PushReport()
        # Names of the submissions that the server failed on
        self.server_failures: set[str] = set()
        # `{version uid: uid in the destination}`, newest first
        self.version_uids: dict[str, str] = {}
        self._destination = destination
        self._lock = threading.Lock()
        self._options = options
        self._private_keys = private_keys
        self._public_key = load_public_key(public_key) if public_key else None
        self._store = store

    def add_unchanged(self) -> None:
        with self._lock:
            self.report.unchanged += 1

    def check_confidentiality(self, has_encrypted_submissions: bool) -> None:
        if (
            has_encrypted_submissions
            and not self._public_key
            and not self._options.can_send_decrypted
        ):
            raise ConfidentialityError(
                f'This data is encrypted, but {self._destination.name!r} is not an '
                'encrypted project: anyone who has access to that project could read it'
            )

    def send(self, submission: OutgoingSubmission) -> str | None:
        """
        Send a submission. If the project has all of it, return the uuid it had when
        what was sent was prepared, which may be before it was edited. What goes wrong
        with this submission only is in the report.
        """

        try:
            with self._store.staging_dir() as staging_dir:
                is_new, uuid = self._send(submission, staging_dir)
        except (OSError, DecryptionError, SubmissionError) as e:
            self.report.failed[submission.name] = _describe_local_error(e)
            if isinstance(e, ServerFailureError):
                self.server_failures.add(submission.name)
            return None
        with self._lock:
            if is_new and submission.replaced_uuid:
                self.report.updated += 1
            elif is_new:
                self.report.sent += 1
                if submission.is_draft:
                    self.report.warn(DRAFTS_MESSAGE, submission.name)
            else:
                self.report.unchanged += 1
        return None if submission.missing_files else uuid

    def has_files(self, root_uuid: str, names: set[str]) -> bool:
        """
        Tell whether the project has all these files for a submission.
        """

        if not names:
            return True
        destination = self._destination
        try:
            current_names = destination.kpi.get_attachment_names(
                destination.asset_uid, root_uuid
            )
        except ApiError as e:
            if e.status_code not in SERVER_FAILURE_STATUS_CODES:
                raise
            return False
        return current_names is not None and names <= current_names

    def _check_files(
        self, submission: OutgoingSubmission, instance_id: str, count: int
    ) -> None:
        """
        Check that the project has the `count` files of an encrypted submission, whose
        data cannot be compared.
        """

        destination = self._destination
        current_names = destination.kpi.get_attachment_names(
            destination.asset_uid, instance_id.removeprefix('uuid:')
        )
        if current_names is None:
            self.report.warn(UNCHECKED_FILES_MESSAGE, submission.name)
        elif len(current_names) < count:
            raise SubmissionError(NOT_ALL_FILES_MESSAGE)

    def _fix_versions(self, xml: SubmissionXml, name: str) -> str:
        """
        Name the versions as the destination does, and return the one that the
        submission was collected with, or the current one if it does not say it.
        """

        version_ids = xml.get_version_ids()
        form_versions = xml.get_form_versions()
        # Old submissions may name several versions, the newest one is right
        collected_uid = next(
            (uid for uid in self.version_uids if uid in version_ids), None
        )
        unknown_uids = [uid for uid in form_versions if uid not in self.version_uids]
        if collected_uid is None:
            unknown_uids += version_ids
        if unknown_uids:
            raise SubmissionError(
                'the project does not have the version '
                f'{", ".join(dict.fromkeys(unknown_uids))} of the form'
            )

        xml.replace_versions(self.version_uids)
        if len({*form_versions, collected_uid} - {None}) > 1:
            self.report.warn(LOST_HISTORY_MESSAGE, name)
        if collected_uid is None:
            self.report.warn(FORCED_VERSION_MESSAGE, name)
            xml.set_version(self._destination.deployed_version_uid)
            return self._destination.deployed_version_uid
        return self.version_uids[collected_uid]

    def _send(
        self, submission: OutgoingSubmission, staging_dir: Path
    ) -> tuple[bool, str]:
        """
        Return whether the project got anything new, and the uuid of what it has.
        """

        directory, files = submission.directory, submission.files
        if submission.is_encrypted:
            envelope = Envelope.from_xml((directory / SUBMISSION_FILENAME).read_bytes())
            directory = make_private_dir(staging_dir / 'decrypted')
            result = decrypt_folder(submission.directory, self._private_keys, directory)
            files = envelope.get_decrypted_filenames()
            if result.signature_status != SignatureStatus.VALID:
                self.report.warn(UNVERIFIED_SIGNATURE_MESSAGE, submission.name)

        xml = SubmissionXml((directory / SUBMISSION_FILENAME).read_bytes())
        version_uid = self._fix_versions(xml, submission.name)
        if submission.replaced_uuid:
            xml.set_edit(
                submission.root_uuid, submission.replaced_uuid, submission.uuid
            )
        elif not xml.fix_uuids(submission.root_uuid):
            self.report.warn(UNKNOWN_ROOT_UUID_MESSAGE, submission.name)
        destination = self._destination
        xml.set_project(
            destination.asset_uid,
            destination.asset['deployment__uuid'],
            submission.submission_date,
        )
        paths = {
            xml.get_original_filename(name): directory / local_name
            for local_name, name in files.items()
        }
        if submission.missing_files:
            self._warn_about_files(
                MISSING_FILES_MESSAGE, submission, submission.missing_files
            )

        try:
            if self._public_key:
                return self._send_encrypted(submission, xml, paths, staging_dir)
            dropped_files = get_dropped_files(
                xml.get_file_paths(paths),
                destination.get_content(destination.deployed_version_uid),
                destination.get_content(version_uid),
            )
            if dropped_files:
                self._warn_about_files(DROPPED_FILES_MESSAGE, submission, dropped_files)
            if submission.replaced_uuid:
                # The edit keeps the ones that the project has
                current_names = destination.kpi.get_attachment_names(
                    destination.asset_uid, submission.root_uuid
                )
                paths = {
                    name: path
                    for name, path in paths.items()
                    if unicodedata.normalize('NFC', name) not in (current_names or ())
                }
            return destination.openrosa.submit(bytes(xml), paths), submission.uuid
        except ApiError as e:
            if submission.replaced_uuid and e.status_code in REPLACED_STATUS_CODES:
                # Since `_match_project()`
                raise SubmissionError(EDITED_TWICE_MESSAGE) from e
            if e.status_code == 409:
                raise SubmissionError(
                    'the project already has this submission, with other data or '
                    'other files'
                ) from e
            if e.status_code in SUBMISSION_ERROR_STATUS_CODES:
                raise SubmissionError(str(e)) from e
            if e.status_code in SERVER_FAILURE_STATUS_CODES:
                raise ServerFailureError(str(e)) from e
            raise

    def _send_encrypted(
        self,
        submission: OutgoingSubmission,
        xml: SubmissionXml,
        files: dict[str, Path],
        staging_dir: Path,
    ) -> tuple[bool, str]:
        """
        Encrypt then send a submission, or send the rest of it if it was interrupted.
        Return the same as `_send()`.
        """

        destination, openrosa = self._destination, self._destination.openrosa
        instance_id = xml.instance_id or ''
        upload = self._store.get_upload(destination.key, instance_id)
        is_resumed = upload is not None
        if upload:
            content, paths, uuid = upload.xml, upload.files, upload.uuid
        else:
            content, paths = encrypt_submission(
                bytes(xml),
                files,
                self._public_key,
                destination.asset_uid,
                instance_id,
                make_private_dir(staging_dir / 'encrypted'),
                submission.submission_date,
            )
            uuid = submission.uuid
            openrosa.cancellation.check()
            if instance_id and openrosa.is_split(content, paths):
                # Before the first request: the application may be closed at any time
                upload = self._store.save_upload(
                    destination.key, instance_id, uuid, content, paths
                )
                paths = upload.files

        try:
            is_new = openrosa.submit(content, paths)
        except ApiError as e:
            is_conflict = e.status_code == 409
            if upload and (is_conflict or not (is_resumed or e.is_partial)):
                self._store.delete_upload(upload)
            if not is_conflict:
                raise
            # Somebody sent it already, encrypted another time
            self._check_files(submission, instance_id, len(paths))
            return False, submission.uuid
        if upload:
            self._store.delete_upload(upload)
        return is_new, uuid

    def _warn_about_files(
        self, message: str, submission: OutgoingSubmission, filenames: list[str]
    ) -> None:
        self.report.warn(message, submission.name, ', '.join(filenames))


def _copy_version(
    store: ProjectStore, destination: Destination, version: dict, openrosa_url: str
) -> None:
    # KPI deploys `$autoname`, but refuses two questions with the same `name`
    survey = [
        (
            {**row, 'name': row['$autoname']}
            if row.get('name') and row.get('$autoname')
            else row
        )
        for row in version['content'].get('survey') or []
    ]
    settings = get_settings(version)
    if settings.get('public_key') or settings.get('submission_url'):
        # The original one belongs to the other server, which would get the data
        settings = {**settings, 'submission_url': f'{openrosa_url}/submission'}
    copy_uid = destination.deploy_version(
        {**version['content'], 'settings': settings, 'survey': survey}
    )
    store.add_copied_version(destination.key, version['uid'], copy_uid)


def _get_outgoing_submission(
    store: ProjectStore, entry: SubmissionEntry, sender: _Sender
) -> OutgoingSubmission:
    submission = OutgoingSubmission(
        name=entry.folder,
        directory=store.get_submission_dir(entry),
        files=entry.files,
        is_encrypted=entry.is_encrypted,
        root_uuid=entry.root_uuid,
        submission_date=entry.submission_time or None,
        missing_files=[*entry.missing_files],
        uuid=entry.uuid,
    )
    if not entry.is_decrypted:
        return submission

    if entry.signature_status != SignatureStatus.VALID.value:
        sender.report.warn(UNVERIFIED_SIGNATURE_MESSAGE, entry.folder)
    envelope = Envelope.from_xml(
        (submission.directory / SUBMISSION_FILENAME).read_bytes()
    )
    return replace(
        submission,
        directory=store.get_decrypted_dir(entry),
        files=envelope.get_decrypted_filenames(),
        is_encrypted=False,
    )


def _add_project_files(
    store: ProjectStore,
    destination: Destination,
    report: PushReport,
    threads: int,
    missing_versions: list[dict],
) -> None:
    """
    Add to a copy the files of the form and the layers of the map that it does not
    have: one may have failed when it was created, or the original got more since.
    """

    current_files = {
        (file['file_type'], file['metadata'].get('filename'))
        for file in destination.asset.get('files') or []
    }
    files = [
        (path, file)
        for path, file in store.get_project_files().items()
        if _is_available(path, file)
        and (file['file_type'], file['metadata']['filename']) not in current_files
    ]
    lock = threading.Lock()

    def _upload(item: tuple[Path, dict]) -> None:
        path, file = item
        try:
            destination.kpi.upload_project_file(destination.asset_uid, file, path)
        except ApiError as e:
            if e.status_code not in PROJECT_FILE_ERROR_STATUS_CODES:
                raise
            with lock:
                report.warn(
                    FAILED_PROJECT_FILES_MESSAGE, file['metadata']['filename'], str(e)
                )
            return
        if not missing_versions:
            # A deployment gives them to Collect and Enketo
            with lock:
                report.warn(ADDED_PROJECT_FILES_MESSAGE, file['metadata']['filename'])

    for _ in map_in_threads(_upload, files, threads):
        pass


def _describe_local_error(error: Exception) -> str:
    if isinstance(error, OSError):
        return f'its files cannot be read: {error}'
    return str(error)


def _get_file_names(store: ProjectStore, entry: SubmissionEntry) -> set[str]:
    """
    Return the names of the files that the project gets with a submission.
    """

    names = entry.files.values()
    if entry.is_encrypted:
        path = store.get_submission_dir(entry) / SUBMISSION_FILENAME
        names = Envelope.from_xml(path.read_bytes()).get_decrypted_filenames().values()
    return {unicodedata.normalize('NFC', name) for name in names}


def _get_previous_uuid(store: ProjectStore, entry: SubmissionEntry) -> str | None:
    """
    Return the uuid of the version that a submission replaced, if it was edited.
    """

    if entry.is_decrypted:
        directory = store.get_decrypted_dir(entry)
    elif entry.is_encrypted:
        return None
    else:
        directory = store.get_submission_dir(entry)
    try:
        xml = SubmissionXml((directory / SUBMISSION_FILENAME).read_bytes())
    except (OSError, SubmissionError):
        return None
    return xml.deprecated_uuid


def _match_project(
    store: ProjectStore,
    destination: Destination,
    entries: list[SubmissionEntry],
    deliveries: dict[int, str],
    is_encrypted: bool,
    report: PushReport,
) -> tuple[dict[int, str], set[int]]:
    """
    Compare the submissions of `entries` with what the project has. Return
    `{submission id: uuid in the project}` of the ones that replace a previous
    version there, and the ids of the ones that it may have already, from another
    computer or another tool. What prevents the others is in the report.

    The project is only read if it matters: some submissions were edited since they
    were sent, or it holds more than what was sent from here.
    """

    edited_entries = [entry for entry in entries if entry.id in deliveries]
    unknown_entries = [entry for entry in entries if entry.id not in deliveries]
    if is_encrypted:
        # The server recognizes the submissions it has, even encrypted another time
        report.failed.update(
            (e.folder, EDITED_ENCRYPTED_MESSAGE) for e in edited_entries
        )
        return {}, set()

    username = destination.kpi.get_username()
    can_edit = can_edit_submissions(destination.asset, username)
    if not can_edit:
        report.failed.update((e.folder, EDITED_REFUSED_MESSAGE) for e in edited_entries)
        edited_entries = []
    count = destination.asset.get('deployment__submission_count')
    may_have_others = count is None or count > len(deliveries)
    if not (edited_entries or unknown_entries and may_have_others):
        return {}, set()
    if not can_view_submissions(destination.asset, username):
        report.failed.update((e.folder, EDITED_HIDDEN_MESSAGE) for e in edited_entries)
        return {}, set()

    if unknown_entries and not may_have_others:
        unknown_entries = []
    current_uuids = {
        root_uuid: summary.uuid
        for root_uuid, summary in destination.get_summaries(
            {entry.root_uuid for entry in edited_entries + unknown_entries}
        ).items()
    }
    edits = store.get_edits(destination.key)
    replaced_uuids, existing_ids = {}, set()
    for entry in edited_entries + unknown_entries:
        is_known = entry.id in deliveries
        current_uuid = current_uuids.get(entry.root_uuid)
        edit_uuid, edit_replaced_uuid = edits.get(entry.id, (None, None))
        if current_uuid is None:
            if is_known:
                report.failed[entry.folder] = EDITED_DELETED_MESSAGE
        elif current_uuid == entry.uuid == edit_uuid:
            # The last attempt was interrupted. Files may be missing, and the server
            # only adds them if the XML is the same
            replaced_uuids[entry.id] = edit_replaced_uuid
        elif current_uuid == entry.uuid and is_known:
            # Another tool sent the same version
            store.add_delivery(destination.key, entry, entry.uuid)
            report.unchanged += 1
        elif current_uuid == entry.uuid:
            existing_ids.add(entry.id)
        elif current_uuid in (entry.root_uuid, deliveries.get(entry.id), edit_uuid) or (
            not is_known and current_uuid == _get_previous_uuid(store, entry)
        ):
            # Nobody edited it there. The first time, it got its root uuid
            if can_edit:
                replaced_uuids[entry.id] = current_uuid
            else:
                report.failed[entry.folder] = EDITED_REFUSED_MESSAGE
        else:
            report.failed[entry.folder] = (
                EDITED_TWICE_MESSAGE if is_known else OTHER_VERSION_MESSAGE
            )
    return replaced_uuids, existing_ids


def _get_version_to_wait_for(
    store: ProjectStore,
    destination: Destination,
    entry: SubmissionEntry,
    missing_versions: list[dict],
    is_destination_encrypted: bool,
) -> str | None:
    """
    Return the version that has to be deployed right before `entry` is sent, or
    `None` if it can be sent first.

    The server deletes the files whose question is neither in the deployed form
    nor in the version of the submission, and only keeps that one of the versions
    that a submission went through. It matters when a question was removed from
    the form: the last version that has it must still be the deployed one.
    """

    if not missing_versions:
        return None
    last_uid = missing_versions[-1]['uid']
    if not entry.files or entry.is_encrypted or is_destination_encrypted:
        # Nothing is ever deleted from an encrypted submission. One that was encrypted
        # is never edited either, even once decrypted: the version that it was
        # collected with has all its questions
        return last_uid

    # Newest first
    contents = {v['uid']: v['content'] for v in store.get_versions()}
    xml = SubmissionXml(
        (store.get_submission_dir(entry) / SUBMISSION_FILENAME).read_bytes()
    )
    version_ids = {*xml.get_version_ids(), *xml.get_form_versions()}
    collected_uid = next(
        (uid for uid in contents if uid in xml.get_version_ids()), None
    )
    if collected_uid is None:
        return last_uid

    file_paths = xml.get_file_paths(
        [xml.get_original_filename(name) for name in entry.files.values()]
    )
    missing_uids = {version['uid'] for version in missing_versions}
    for uid, content in contents.items():
        if not get_dropped_files(file_paths, content, contents[collected_uid]):
            return uid if uid in missing_uids else None
        if uid in version_ids or uid not in missing_uids:
            # The versions that the submission names must be deployed before it
            break
    return last_uid


def _is_available(path: Path, file: dict) -> bool:
    # The server downloads by itself the files that come from a URL
    return path.exists() or bool(file['metadata'].get('redirect_url'))


def _load_destination_keys(
    destination: Destination,
    key_store: KeyStore,
    get_passphrase: Callable[[RegisteredKey], str],
) -> list[RSAPrivateKey]:
    """
    Return the private keys of every version of the form.
    """

    public_keys = {
        normalize_public_key(public_key)
        for uid in destination.get_version_uids()
        if (
            public_key := get_settings({'content': destination.get_content(uid)}).get(
                'public_key'
            )
        )
    }
    keys = [key for public_key in public_keys if (key := key_store.find(public_key))]
    if not keys:
        raise MissingKeyError(sorted(public_keys))
    return [key_store.load(key, get_passphrase) for key in keys]
