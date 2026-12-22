import json
import tempfile
import zipfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from kobo_courier.constants import ENKETO_META_FILENAME, SUBMISSION_FILENAME
from kobo_courier.crypto import is_encrypted
from kobo_courier.exceptions import CourierError, SubmissionError
from kobo_courier.submission import OutgoingSubmission, SubmissionXml


@dataclass
class EnketoExport:
    """
    The submissions that Enketo exported from a browser.
    """

    submissions: list[OutgoingSubmission] = field(default_factory=list)
    # The projects they were collected for, only one as a rule
    form_ids: set[str] = field(default_factory=set)
    # The ones that were not finalized. Enketo never encrypts them, and leaves the
    # data of the questions that are hidden
    drafts: list[OutgoingSubmission] = field(default_factory=list)
    # The ones that Enketo listed, but did not export. It names each folder after
    # the time of the submission, so two of the same second share one
    lost: list[str] = field(default_factory=list)
    # `{name: root uuid}`, of all of them but the ones that cannot be read
    root_uuids: dict[str, str] = field(default_factory=dict)


def is_export(source: str) -> bool:
    """
    Tell whether `source` is the path of an export, rather than a project uid.
    """

    path = Path(source).expanduser()
    return path.suffix.lower() == '.zip' or path.is_dir()


@contextmanager
def open_export(path: Path) -> Iterator[EnketoExport]:
    """
    Read a ZIP file, or the folder that it becomes once extracted: Safari does it
    without asking.
    """

    if path.is_dir():
        yield _read(path)
        return

    with tempfile.TemporaryDirectory(prefix='kobo-courier-') as directory:
        try:
            with zipfile.ZipFile(path) as file:
                file.extractall(directory)
        except (OSError, RuntimeError, zipfile.BadZipFile) as e:
            # `RuntimeError` is for a file protected by a password
            raise CourierError(f'{path} cannot be read: {e}') from e
        yield _read(Path(directory))


def _get_records(directory: Path) -> dict[str, dict]:
    """
    Return what Enketo says of each submission, by `instanceID`.
    """

    path = next(iter(sorted(directory.rglob(ENKETO_META_FILENAME))), None)
    if path is None:
        return {}
    try:
        records = json.loads(path.read_text(encoding='utf-8'))
        return {record['instanceID']: record for record in records}
    except (ValueError, TypeError, KeyError) as e:
        raise CourierError(f'{path.name} cannot be read: {e}') from e


def _read(directory: Path) -> EnketoExport:
    export = EnketoExport()
    records = _get_records(directory)
    paths = sorted(directory.rglob(SUBMISSION_FILENAME))
    if not paths:
        raise CourierError('This is not an export of Enketo, it has no submission')

    for path in paths:
        folder = path.parent
        try:
            xml = path.read_bytes()
            submission = SubmissionXml(xml)
            is_submission_encrypted = is_encrypted(xml)
        except SubmissionError:
            # Sending it will tell why it cannot be read
            submission, is_submission_encrypted = None, False
        record = records.pop(submission and submission.instance_id, {})
        if submission and submission.form_id:
            export.form_ids.add(submission.form_id)
        if submission and submission.root_uuid:
            export.root_uuids[folder.name] = submission.root_uuid
        outgoing_submission = OutgoingSubmission(
            name=folder.name,
            directory=folder,
            files={
                file.name: file.name
                for file in sorted(folder.iterdir())
                if file.is_file() and file.name != SUBMISSION_FILENAME
                # e.g. `.DS_Store`
                and not file.name.startswith('.')
            },
            is_encrypted=is_submission_encrypted,
            missing_files=record.get('failed files', []),
            is_draft=bool(record.get('draft')),
        )
        if outgoing_submission.is_draft:
            export.drafts.append(outgoing_submission)
        else:
            export.submissions.append(outgoing_submission)

    for instance_id, record in records.items():
        if not record.get('draft'):
            name = f'{record.get("folder")} ({instance_id})'
            export.lost.append(name)
            export.root_uuids[name] = instance_id.removeprefix('uuid:')
    return export
