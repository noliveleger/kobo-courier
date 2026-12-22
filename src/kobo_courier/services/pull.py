import os
import shutil
import threading
from collections import Counter
from collections.abc import Callable, Iterable, Iterator
from contextlib import closing
from dataclasses import dataclass, field, replace
from itertools import batched, chain
from pathlib import Path

from kobo_courier.access import get_pull_refusal
from kobo_courier.api.kpi import KpiClient, SubmissionSummary, get_summary
from kobo_courier.constants import DEFAULT_THREADS, SUBMISSION_FILENAME
from kobo_courier.crypto import is_encrypted
from kobo_courier.exceptions import ApiError, CourierError
from kobo_courier.keys import KeyStore
from kobo_courier.parallel import map_in_threads
from kobo_courier.paths import make_private_dir
from kobo_courier.services.constants import (
    FILE_ERROR_STATUS_CODES,
    LIST_ERROR_STATUS_CODES,
    PULL_BATCH_SIZE,
    SERVER_FAILURE_STATUS_CODES,
)
from kobo_courier.services.decrypt import get_public_keys, get_registered_keys
from kobo_courier.services.failures import FailureCounter
from kobo_courier.services.keys import (
    KeyChange,
    find_key_change,
    get_deployed_public_key,
)
from kobo_courier.storage import (
    ProjectStore,
    SubmissionEntry,
    get_attachment_filenames,
)
from kobo_courier.xml import ensure_xml_declaration


@dataclass
class PullReport:
    created: int = 0
    updated: int = 0
    # Only their validation status changed, so nothing was downloaded
    statuses: int = 0
    unchanged: int = 0
    deleted: int = 0
    # Versions of the form that were deployed since the last download
    new_versions: int = 0
    # Submissions whose transcripts, translations or analysis changed
    supplements: int = 0
    # Submissions downloaded without some of their files
    incomplete: list[SubmissionEntry] = field(default_factory=list)
    # Submissions that the server lists, but whose content is lost or unreadable
    unavailable: list[str] = field(default_factory=list)
    # `{error: submissions}`, for the ones that the server refused to give
    refused: dict[str, list[str]] = field(default_factory=dict)
    # Files that the form uses, which could not be downloaded
    missing_project_files: list[str] = field(default_factory=list)
    # Submissions whose transcripts, translations or analysis could not be downloaded
    missing_supplements: list[str] = field(default_factory=list)
    # Error that stopped everything
    interruption: str | None = None
    # The form is not encrypted with the registered keys anymore
    key_change: KeyChange | None = None

    def __str__(self) -> str:
        lines = [f'Warning: {self.key_change}', ''] if self.key_change else []
        lines += [
            f'{self.created} new submissions downloaded',
            f'{self.updated} submissions downloaded again',
            f'{self.unchanged} submissions already up to date',
            *([f'{self.statuses} new validation statuses'] if self.statuses else []),
            (
                f'{self.deleted} submissions deleted from the server since the last '
                'download'
            ),
        ]
        if self.new_versions:
            lines.append(f'{self.new_versions} new versions of the form downloaded')
        if self.supplements:
            lines.append(
                'Transcripts, translations or analysis downloaded for '
                f'{self.supplements} submissions'
            )
        if self.interruption:
            lines += [
                '',
                f'Stopped before the end. {self.interruption}',
                'The next time, it carries on from there',
            ]
        if self.incomplete:
            lines += ['', f'{len(self.incomplete)} submissions with missing files:']
            for entry in self.incomplete:
                problems = [
                    *(f'{name}: {why}' for name, why in entry.missing_files.items()),
                    *(
                        f'{name}: deleted from the server'
                        for name in entry.deleted_files
                    ),
                ]
                lines.append(f'- {entry.folder} (id {entry.id})')
                lines += [f'    {problem}' for problem in problems]
        if self.unavailable:
            lines += ['', 'Not downloaded, their content is lost or unreadable:']
            lines += [f'- {name}' for name in self.unavailable]
        for error, names in self.refused.items():
            lines += ['', f'{len(names)} submissions not downloaded. {error}:']
            lines += [f'- {name}' for name in sorted(names)]
        if self.missing_project_files:
            lines += ['', 'Files of the form that could not be downloaded:']
            lines += [f'- {name}' for name in self.missing_project_files]
        if self.missing_supplements:
            lines += [
                '',
                'Transcripts, translations or analysis that could not be downloaded:',
            ]
            lines += [f'- {name}' for name in self.missing_supplements]
        return '\n'.join(lines)

    @property
    def is_complete(self) -> bool:
        return not (
            self.interruption
            or self.unavailable
            or self.refused
            or self.missing_supplements
            or any(entry.missing_files for entry in self.incomplete)
        )

    def count_problems(self) -> Counter[str]:
        """
        Return what is missing on this computer, with its number of submissions.
        """

        problems = Counter(
            f'some files could not be downloaded, {why}'
            for entry in self.incomplete
            for why in set(entry.missing_files.values())
        )
        problems['not downloaded, the content is lost or unreadable'] = len(
            self.unavailable
        )
        for error, names in self.refused.items():
            problems[f'not downloaded. {error}'] = len(names)
        problems[
            'the transcripts, translations or analysis could not be downloaded'
        ] = len(self.missing_supplements)
        return +problems


def get_advanced_features(client: KpiClient, store: ProjectStore) -> list[dict]:
    """
    Return what the transcripts, the translations and the analysis need, if the
    server has them.
    """

    try:
        return client.get_advanced_features(store.asset_uid)
    except ApiError as e:
        if e.status_code != 404:
            raise
        return []


def pull_project(
    client: KpiClient,
    store: ProjectStore,
    key_store: KeyStore,
    refresh: bool = False,
    on_progress: Callable[[int, int], None] | None = None,
    threads: int = DEFAULT_THREADS,
) -> PullReport:
    """
    Bring the local copy of a project up to date with the server.

    Only new and changed submissions are downloaded, so an interrupted download
    carries on where it stopped. `refresh` downloads everything again. Nothing
    is ever deleted locally. Once the submissions are listed, an error that stops
    everything is in the report, with what was downloaded before.

    The submissions of an encrypted project are useless without its private key,
    so nothing is downloaded until the key is registered.
    """

    asset = client.get_asset(store.asset_uid)
    if refusal := get_pull_refusal(asset, client.get_username()):
        raise CourierError(f'This project cannot be downloaded: {refusal}')

    store.initialize()
    store.clear_staging_dirs()
    advanced_features = get_advanced_features(client, store)
    new_versions = _pull_form(client, store, asset, advanced_features, threads)
    if get_public_keys(store):
        # Only to fail before anything is downloaded
        get_registered_keys(store, key_store)
    project_url = f'{client.url}/{store.asset_uid}'
    public_key = (
        get_deployed_public_key(client, asset) if asset['has_deployment'] else None
    )
    if public_key:
        # Not the keys of the previous versions: forgetting that the project uses
        # them must last
        key_store.link(public_key, project_url, asset['name'])
    key_change = find_key_change(key_store, project_url, asset['name'], public_key)

    entries = {entry.id: entry for entry in store.get_entries()}
    summaries = list(client.iterate_submission_summaries(store.asset_uid))
    pending_summaries, new_statuses = [], []
    for summary in summaries:
        entry = entries.get(summary.id)
        if (
            refresh
            or entry is None
            or entry.missing_files
            or entry.is_deleted
            or replace(entry.summary, validation_status=summary.validation_status)
            != summary
        ):
            pending_summaries.append(summary)
        elif entry.validation_status != summary.validation_status:
            # The rest of the submission is the same
            new_statuses.append(
                replace(entry, validation_status=summary.validation_status)
            )
    store.update_statuses(new_statuses)
    digests = store.get_supplement_digests()
    new_digests = {
        summary.id: summary.supplement_digest
        for summary in summaries
        if digests.get(summary.id, '') != summary.supplement_digest
        or (refresh and summary.supplement_digest)
    }
    if not advanced_features:
        # They were all disabled, or the server is too old
        new_digests = {}

    report = PullReport(
        unchanged=len(summaries) - len(pending_summaries) - len(new_statuses),
        statuses=len(new_statuses),
        new_versions=new_versions,
        key_change=key_change,
    )
    # If the server always fails on some of them, the others must not wait behind
    pending_summaries.sort(
        key=lambda summary: (
            summary.id in entries and bool(entries[summary.id].missing_files)
        )
    )
    try:
        _pull_data(
            client,
            store,
            pending_summaries,
            new_digests,
            entries,
            report,
            on_progress,
            threads,
        )
    except ApiError as e:
        report.interruption = str(e)
    report.incomplete.sort(key=lambda entry: entry.id)
    report.missing_supplements.sort()

    deleted_ids = {entry.id for entry in entries.values() if not entry.is_deleted}
    deleted_ids -= {summary.id for summary in summaries}
    store.mark_deleted(deleted_ids)
    report.deleted = len(deleted_ids)
    if not report.interruption:
        store.mark_pulled()

    return report


def _get_submissions(
    client: KpiClient,
    store: ProjectStore,
    summaries: Iterable[SubmissionSummary],
    report: PullReport,
    counter: FailureCounter,
) -> list[tuple[SubmissionSummary, dict, bytes | None]]:
    """
    Return the submissions of `summaries` with their summary and their XML, if the
    server has it, in the same order.
    """

    try:
        submissions = client.get_submissions(
            store.asset_uid, [summary.id for summary in summaries]
        )
        if not submissions:
            # They may have been deleted since they were listed
            return []
        xml_by_id = client.get_submissions_xml(store.asset_uid, submissions)
    except ApiError as e:
        if e.status_code not in LIST_ERROR_STATUS_CODES:
            raise
        # Several threads may add some
        report.refused.setdefault(str(e), []).extend(
            f'{summary.uuid} (id {summary.id})' for summary in summaries
        )
        counter.add(e.status_code in SERVER_FAILURE_STATUS_CODES)
        return []
    submissions_by_id = {submission['_id']: submission for submission in submissions}
    return [
        (summary, submissions_by_id[summary.id], xml_by_id.get(summary.id))
        for summary in summaries
        if summary.id in submissions_by_id
    ]


def _iterate_available(
    submissions: Iterable[tuple[SubmissionSummary, dict, bytes | None]],
    report: PullReport,
) -> Iterator[tuple[SubmissionSummary, dict, bytes]]:
    for summary, submission, xml in submissions:
        if xml is None:
            report.unavailable.append(f'{submission["_uuid"]} (id {submission["_id"]})')
        else:
            yield summary, submission, xml


def _pull_data(
    client: KpiClient,
    store: ProjectStore,
    summaries: list[SubmissionSummary],
    digests: dict[int, str],
    previous_entries: dict[int, SubmissionEntry],
    report: PullReport,
    on_progress: Callable[[int, int], None] | None,
    threads: int,
) -> None:
    """
    Download the submissions of `summaries`, then the supplements of `digests`.
    """

    counter = FailureCounter()
    lock = threading.Lock()
    total = len(summaries) + len(digests)
    if on_progress:
        on_progress(0, total)

    def _save_submission(submission: tuple[SubmissionSummary, dict, bytes]) -> None:
        summary, data, xml = submission
        previous_entry = previous_entries.get(summary.id)
        entry, has_failed = _pull_submission(
            client, store, summary, data, xml, previous_entry
        )
        with lock:
            if entry.missing_files or entry.deleted_files:
                report.incomplete.append(entry)
            if previous_entry:
                report.updated += 1
            else:
                report.created += 1
        counter.add(has_failed)

    def _save_supplement(entry: SubmissionEntry) -> None:
        status_code = _pull_supplement(client, store, entry, digests[entry.id])
        has_failed = status_code in SERVER_FAILURE_STATUS_CODES
        with lock:
            if status_code:
                report.missing_supplements.append(
                    f'{entry.folder}: error {status_code} from the server'
                )
            else:
                report.supplements += 1
        if has_failed:
            store.add_failure(store.key, entry)
        counter.add(has_failed)

    report.missing_project_files = _pull_project_files(client, store, threads)
    batches = map_in_threads(
        lambda batch: _get_submissions(client, store, batch, report, counter),
        batched(summaries, PULL_BATCH_SIZE),
        threads,
    )
    done = 0
    # Otherwise its threads would stay until Python deletes it, after an error
    with closing(batches):
        submissions = _iterate_available(chain.from_iterable(batches), report)
        for _ in map_in_threads(_save_submission, submissions, threads):
            done += 1
            if on_progress:
                on_progress(done, total)

    failures = store.get_failures(store.key)
    entries = [entry for entry in store.get_entries() if entry.id in digests]
    entries.sort(key=lambda entry: entry.id in failures)
    for _ in map_in_threads(_save_supplement, entries, threads):
        done += 1
        if on_progress:
            on_progress(done, total)


def _pull_form(
    client: KpiClient,
    store: ProjectStore,
    asset: dict,
    advanced_features: list[dict],
    threads: int,
) -> int:
    """
    Save the project and the deployed versions of its form, and return how many of
    them are new.

    Older versions are needed too: they may hold questions, repeat groups and
    encryption keys that the current one does not have anymore.
    """

    version_uids = [
        version['uid'] for version in client.iterate_deployed_versions(store.asset_uid)
    ]
    # A version never changes
    missing_uids = [uid for uid in version_uids if not store.has_version(uid)]
    for version in map_in_threads(
        lambda uid: client.get_version(store.asset_uid, uid), missing_uids, threads
    ):
        store.save_version(version['uid'], version)
    store.save_project(asset, version_uids, advanced_features)
    return len(missing_uids)


def _pull_form_file(
    client: KpiClient, store: ProjectStore, path: Path, file: dict
) -> str | None:
    """
    Save a file that the form uses, and return what went wrong, if anything.
    """

    with store.staging_dir() as staging_dir:
        staging_path = staging_dir / path.name
        try:
            client.download_project_file(store.asset_uid, file['uid'], staging_path)
        except ApiError as e:
            if e.status_code not in FILE_ERROR_STATUS_CODES:
                raise
            filename = file['metadata']['filename']
            return f'{filename}: error {e.status_code} from the server'
        make_private_dir(path.parent)
        staging_path.replace(path)
    return None


def _pull_project_files(
    client: KpiClient, store: ProjectStore, threads: int
) -> list[str]:
    """
    Save the files that the form and the map use, and return what went wrong. They
    are needed to create the same project elsewhere.
    """

    missing_files = [
        (path, file)
        for path, file in store.get_project_files().items()
        # The server downloads the ones that come from a URL by itself
        if not (path.exists() or file['metadata'].get('redirect_url'))
    ]
    errors = map_in_threads(
        lambda item: _pull_form_file(client, store, *item), missing_files, threads
    )
    return sorted(filter(None, errors))


def _pull_submission(
    client: KpiClient,
    store: ProjectStore,
    listed_summary: SubmissionSummary,
    submission: dict,
    xml: bytes,
    previous_entry: SubmissionEntry | None,
) -> tuple[SubmissionEntry, bool]:
    """
    Save a submission with its attachments, and return its new state and whether the
    server failed on one of them.

    The files of its previous version are kept rather than downloaded again. The
    server refuses a file with the same name as another one of the submission but
    with another content, see `save_attachments()` in KPI.
    """

    # It may have changed since it was listed, but not its root uuid
    summary = replace(get_summary(submission), root_uuid=listed_summary.root_uuid)
    previous_paths = {}
    if previous_entry:
        directory = store.get_submission_dir(previous_entry)
        previous_paths = {
            name: directory / local_name
            for local_name, name in previous_entry.files.items()
        }
    attachments = submission.get('_attachments') or []
    available_attachments = [a for a in attachments if not a.get('is_deleted')]
    filenames = get_attachment_filenames(available_attachments)
    files, missing_files = {}, {}
    has_failed = False

    with store.staging_dir() as staging_dir:
        (staging_dir / SUBMISSION_FILENAME).write_bytes(ensure_xml_declaration(xml))

        for attachment in available_attachments:
            filename = filenames[attachment['uid']]
            path = staging_dir / filename
            previous_path = previous_paths.get(attachment['media_file_basename'])
            if previous_path and _copy_file(previous_path, path):
                files[filename] = attachment['media_file_basename']
                continue
            try:
                client.download_attachment(
                    store.asset_uid, summary.id, attachment['uid'], path
                )
            except ApiError as e:
                if e.status_code not in FILE_ERROR_STATUS_CODES:
                    raise
                path.unlink(missing_ok=True)
                missing_files[filename] = f'error {e.status_code} from the server'
                has_failed |= e.status_code in SERVER_FAILURE_STATUS_CODES
            else:
                files[filename] = attachment['media_file_basename']

        with store.lock:
            entry = SubmissionEntry(
                id=summary.id,
                uuid=summary.uuid,
                root_uuid=summary.root_uuid,
                folder=store.get_folder(summary),
                submission_time=submission.get('_submission_time') or '',
                submitted_by=submission.get('_submitted_by') or '',
                validation_status=summary.validation_status,
                is_encrypted=is_encrypted(xml),
                files=files,
                missing_files=missing_files,
                deleted_files=[
                    a['media_file_basename'] for a in attachments if a.get('is_deleted')
                ],
            )
            store.save_submission(entry, staging_dir)
    return entry, has_failed


def _copy_file(source: Path, destination: Path) -> bool:
    """
    Put a file at `destination` without changing `source`, if it exists.
    """

    try:
        # Same disk, see `ProjectStore.staging_dir()`
        os.link(source, destination)
    except FileNotFoundError:
        return False
    except OSError:
        try:
            shutil.copyfile(source, destination)
        except OSError:
            return False
    return True


def _pull_supplement(
    client: KpiClient, store: ProjectStore, entry: SubmissionEntry, digest: str
) -> int | None:
    """
    Save the transcripts, the translations and the analysis of a submission, and
    return the status code of the error, if any.
    """

    try:
        supplement = client.get_supplement(store.asset_uid, entry.root_uuid)
    except ApiError as e:
        if e.status_code not in FILE_ERROR_STATUS_CODES:
            raise
        return e.status_code
    store.save_supplement(entry, supplement, digest)
    return None
