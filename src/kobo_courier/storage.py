import csv
import hashlib
import json
import shutil
import sqlite3
import tempfile
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass, field, fields, replace
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import urlsplit

from kobo_courier.api.kpi import SubmissionSummary
from kobo_courier.constants import (
    DATABASE_FILENAME,
    DATABASE_SCHEMA,
    JSON_COLUMNS,
    PROJECT_FILE_DIRS,
    SUBMISSION_FILENAME,
    UPLOAD_FILENAME,
)
from kobo_courier.crypto import DecryptedSubmission
from kobo_courier.exceptions import CourierError, ProjectNotPulledError
from kobo_courier.paths import make_hidden_dir, make_private_dir, sanitize_filename

# Several threads of the window may read the same project
REORGANIZATION_LOCK = threading.Lock()


@dataclass(frozen=True)
class SubmissionEntry:
    """
    What is known about a submission.
    """

    id: int
    uuid: str
    root_uuid: str
    # Name of its folder, in `submissions` and in `decrypted`
    folder: str
    submission_time: str
    submitted_by: str
    validation_status: str
    is_encrypted: bool
    # `{local name: name in the submission}`
    files: dict[str, str] = field(default_factory=dict)
    # `{name: reason}`, the next download tries again
    missing_files: dict[str, str] = field(default_factory=dict)
    # Files that were deleted from the server, there is no point in trying again
    deleted_files: list[str] = field(default_factory=list)
    # It was deleted from the server after it was downloaded
    is_deleted: bool = False
    # `None` until the submission is decrypted
    signature_status: str | None = None
    iv_scheme: str | None = None
    decryption_error: str | None = None

    @property
    def is_decrypted(self) -> bool:
        return self.signature_status is not None

    @property
    def summary(self) -> SubmissionSummary:
        return SubmissionSummary(
            id=self.id,
            uuid=self.uuid,
            root_uuid=self.root_uuid,
            validation_status=self.validation_status,
        )


@dataclass(frozen=True)
class EncryptedUpload:
    """
    An encrypted submission that has to be sent in several times.

    The same data is never encrypted twice the same way, and the server refuses to
    add files to a submission whose XML is different. So the files are kept until
    all of them are sent.
    """

    directory: Path
    # The one that the submission had when it was encrypted
    uuid: str
    xml: bytes
    # `{name: path}`
    files: dict[str, Path]


class ProjectStore:
    """
    The local copy of a project.

        <storage>/<server>/<asset uid>/
        ├── submissions/<root uuid>/       submission.xml and its attachments
        ├── decrypted/<root uuid>/         the same, once decrypted
        ├── supplements/<root uuid>.json   transcripts, translations and analysis
        ├── reports/<date>-<operation>.txt, and the errors in a `.csv`
        ├── project/
        │   ├── project.json
        │   ├── versions/<uid>.json        each definition of the form
        │   ├── form_media/                files that the form uses
        │   └── map_layers/                layers added to the map
        └── .courier/                      hidden, for the application only
            ├── courier.sqlite3            state of each submission
            ├── staging/                   what is not complete yet
            └── uploads/                   see `EncryptedUpload`

    The folder of a submission holds nothing else, like in the ZIP file that
    Enketo exports, because any other file would be taken for an attachment.

    A submission is in the database only once all its files are in place.
    """

    def __init__(self, storage_dir: Path, kpi_url: str, asset_uid: str):
        self.asset_uid = asset_uid
        self.directory = (
            storage_dir
            / sanitize_filename(urlsplit(kpi_url).netloc)
            / sanitize_filename(asset_uid)
        )
        # To hold while a folder is chosen then filled
        self.lock = threading.Lock()
        # How it would be called as a destination
        self.key = f'{kpi_url}/{asset_uid}'
        self.server = kpi_url
        self._hidden_dir = self.directory / '.courier'
        self._database_path = self._hidden_dir / DATABASE_FILENAME
        self._project_dir = self.directory / 'project'
        self._project_path = self._project_dir / 'project.json'
        self._staging_lock = threading.Lock()
        self._staging_path = self._hidden_dir / 'staging'
        self._storage_dir = storage_dir
        self._reorganize()

    def add_copied_version(
        self, destination: str, version_uid: str, copy_uid: str
    ) -> None:
        """
        Remember the uid that another project gave to a version of the form.
        """

        self._insert('copied_versions', destination, version_uid, copy_uid)

    def add_copy(self, destination: str) -> None:
        """
        Remember that another project was created from this one.
        """

        self._insert('copies', destination)

    def add_delivery(self, destination: str, entry: SubmissionEntry, uuid: str) -> None:
        """
        Remember that a submission was sent to another project. `uuid` is the one it
        had when what was sent was prepared.
        """

        self._insert('deliveries', destination, entry.id, uuid)

    def add_edit(
        self, destination: str, entry: SubmissionEntry, replaced_uuid: str
    ) -> None:
        """
        Remember that an edit is about to be sent, in place of `replaced_uuid`.
        """

        self._insert('edits', destination, entry.id, entry.uuid, replaced_uuid)

    def add_failure(self, destination: str, entry: SubmissionEntry) -> None:
        """
        Remember that another server failed on a submission. If it always does, the
        others must not wait behind it.
        """

        self._insert('failures', destination, entry.id)

    def add_status_deliveries(
        self, destination: str, entries: Iterable[SubmissionEntry]
    ) -> None:
        """
        Remember that another project has the validation status of these submissions.
        """

        with self._connect() as connection:
            connection.executemany(
                'INSERT OR REPLACE INTO status_deliveries VALUES (?, ?, ?)',
                [(destination, entry.id, entry.validation_status) for entry in entries],
            )

    def add_supplement_delivery(
        self, destination: str, entry: SubmissionEntry, digest: str
    ) -> None:
        """
        Remember that the supplement of a submission was sent to another project.
        """

        self._insert('supplement_deliveries', destination, entry.id, digest)

    def clear_staging_dirs(self) -> None:
        """
        Delete what an operation left behind if it was killed.
        """

        shutil.rmtree(self._staging_path, ignore_errors=True)

    def delete_upload(self, upload: EncryptedUpload) -> None:
        shutil.rmtree(upload.directory, ignore_errors=True)

    def get_copied_versions(self, destination: str) -> dict[str, str]:
        """
        Return `{version uid: uid of its copy}`.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT version_uid, copy_uid FROM copied_versions '
                'WHERE destination = ?',
                (destination,),
            )
            return {version_uid: copy_uid for version_uid, copy_uid in rows}

    def get_copies(self, kpi_url: str) -> list[str]:
        """
        Return the uids of the projects of a server that were created from this one.
        """

        prefix = f'{kpi_url}/'
        with self._connect() as connection:
            rows = connection.execute('SELECT destination FROM copies').fetchall()
        return sorted(
            row['destination'].removeprefix(prefix)
            for row in rows
            if row['destination'].startswith(prefix)
        )

    def get_decrypted_dir(self, entry: SubmissionEntry) -> Path:
        return self.directory / 'decrypted' / entry.folder

    def get_deliveries(self, destination: str) -> dict[int, str]:
        """
        Return `{submission id: uuid it had when it was sent}`.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT submission_id, uuid FROM deliveries WHERE destination = ?',
                (destination,),
            )
            return {submission_id: uuid for submission_id, uuid in rows}

    def get_edits(self, destination: str) -> dict[int, tuple[str, str]]:
        """
        Return `{submission id: (uuid, replaced uuid)}` of the last edits that were
        sent, even if the server never answered.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT submission_id, uuid, replaced_uuid FROM edits '
                'WHERE destination = ?',
                (destination,),
            )
            return {id_: (uuid, replaced_uuid) for id_, uuid, replaced_uuid in rows}

    def get_entries(self) -> list[SubmissionEntry]:
        """
        Return the state of every submission, sorted by id.
        """

        self._check_pulled()
        with self._connect() as connection:
            rows = connection.execute('SELECT * FROM submissions ORDER BY id')
            return [_get_entry(row) for row in rows]

    def get_failures(self, destination: str) -> set[int]:
        """
        Return the ids of the submissions that another server once failed on.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT submission_id FROM failures WHERE destination = ?',
                (destination,),
            )
            return {submission_id for (submission_id,) in rows}

    def get_folder(self, summary: SubmissionSummary) -> str:
        """
        Return the name of the folder of a submission.
        """

        folder = sanitize_filename(summary.root_uuid)
        with self._connect() as connection:
            is_taken = connection.execute(
                'SELECT 1 FROM submissions WHERE folder = ? AND id != ?',
                (folder, summary.id),
            ).fetchone()
        # Should not happen, but must not overwrite another submission
        return f'{folder}-{summary.id}' if is_taken else folder

    def get_project_files(self) -> dict[Path, dict]:
        """
        Return what the server says of each file that the form uses and of each
        layer of the map, by local path.
        """

        return {
            self._project_dir
            / PROJECT_FILE_DIRS[file['file_type']]
            / sanitize_filename(f'{file["uid"]}-{file["metadata"]["filename"]}'): file
            for file in self.get_project().get('files') or []
            # The others are made by the server
            if file['file_type'] in PROJECT_FILE_DIRS
        }

    def get_project(self) -> dict:
        self._check_pulled()
        return json.loads(self._project_path.read_text(encoding='utf-8'))

    def get_pull_date(self) -> str | None:
        """
        Return when the project was last downloaded up to the end, in ISO 8601.
        """

        return self.get_project().get('courier_pull_date')

    def get_status_deliveries(self, destination: str) -> dict[int, str]:
        """
        Return `{submission id: validation status that another project got}`.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT submission_id, status FROM status_deliveries '
                'WHERE destination = ?',
                (destination,),
            )
            return {submission_id: status for submission_id, status in rows}

    def get_submission_dir(self, entry: SubmissionEntry) -> Path:
        return self.directory / 'submissions' / entry.folder

    def get_supplement(self, entry: SubmissionEntry) -> dict:
        """
        Return the transcripts, the translations and the analysis of a submission.
        """

        try:
            return json.loads(
                self._get_supplement_path(entry).read_text(encoding='utf-8')
            )
        except FileNotFoundError:
            return {}

    def get_supplement_deliveries(self, destination: str) -> dict[int, str]:
        """
        Return `{submission id: digest of its supplement when it was sent}`.
        """

        with self._connect() as connection:
            rows = connection.execute(
                'SELECT submission_id, digest FROM supplement_deliveries '
                'WHERE destination = ?',
                (destination,),
            )
            return {submission_id: digest for submission_id, digest in rows}

    def get_supplement_digests(self) -> dict[int, str]:
        """
        Return the digest of the supplement of each submission that has one, by id.
        """

        with self._connect() as connection:
            rows = connection.execute('SELECT submission_id, digest FROM supplements')
            return {submission_id: digest for submission_id, digest in rows if digest}

    def get_upload(self, destination: str, instance_id: str) -> EncryptedUpload | None:
        """
        Return what is left of an upload that was interrupted.
        """

        directory = self._get_upload_dir(destination, instance_id)
        try:
            content = json.loads(
                (directory / UPLOAD_FILENAME).read_text(encoding='utf-8')
            )
        except FileNotFoundError:
            return None
        return EncryptedUpload(
            directory=directory,
            uuid=content['uuid'],
            xml=content['xml'].encode(),
            files={name: directory / path for name, path in content['files'].items()},
        )

    def get_versions(self) -> list[dict]:
        """
        Return every deployed version of the form, newest first.
        """

        return [
            json.loads(self._get_version_path(uid).read_text(encoding='utf-8'))
            for uid in self.get_project()['courier_version_uids']
        ]

    def has_version(self, version_uid: str) -> bool:
        return self._get_version_path(version_uid).exists()

    def initialize(self) -> None:
        make_hidden_dir(self._hidden_dir)
        with self._connect() as connection:
            connection.executescript(DATABASE_SCHEMA)
        gitignore_path = self._storage_dir / '.gitignore'
        if not gitignore_path.exists():
            # The storage may sit in a repository, its content must never be
            # committed
            gitignore_path.write_text('*\n', encoding='utf-8')

    def has_old_pull(self) -> bool:
        """
        Tell whether the project was last downloaded by a version of the application
        that left out the transcripts, the translations and the analysis.
        """

        return 'courier_advanced_features' not in self.get_project()

    def is_copy(self, destination: str) -> bool:
        """
        Tell whether another project was created from this one.
        """

        with self._connect() as connection:
            return bool(
                connection.execute(
                    'SELECT 1 FROM copies WHERE destination = ?', (destination,)
                ).fetchone()
            )

    def mark_deleted(self, ids: Iterable[int]) -> None:
        """
        Flag the submissions that are not on the server anymore. Their files are
        kept.
        """

        with self._connect() as connection:
            connection.executemany(
                'UPDATE submissions SET is_deleted = 1 WHERE id = ?',
                [(submission_id,) for submission_id in ids],
            )

    def mark_pulled(self) -> None:
        """
        Remember that the download of the project went up to the end just now.
        """

        pull_date = datetime.now(UTC).isoformat(timespec='seconds')
        _write_json(
            self._project_path, {**self.get_project(), 'courier_pull_date': pull_date}
        )

    def save_decrypted(
        self, entry: SubmissionEntry, staging_dir: Path, result: DecryptedSubmission
    ) -> None:
        """
        Move the decrypted files of `staging_dir` to their final folder.
        """

        _replace_dir(staging_dir, self.get_decrypted_dir(entry))
        self.update_entry(
            replace(
                entry,
                signature_status=result.signature_status.value,
                iv_scheme=result.iv_scheme.value,
                decryption_error=None,
            )
        )

    def save_project(
        self, asset: dict, version_uids: list[str], advanced_features: list[dict]
    ) -> None:
        # This download may not go up to the end
        pull_date = self.get_pull_date() if self._project_path.exists() else None
        _write_json(
            self._project_path,
            {
                **asset,
                'courier_advanced_features': advanced_features,
                'courier_pull_date': pull_date,
                'courier_version_uids': version_uids,
            },
        )

    def save_submission(self, entry: SubmissionEntry, staging_dir: Path) -> None:
        """
        Move the files of `staging_dir` to their final folder, in place of those
        of the previous version of the submission, if any.
        """

        # What was decrypted belongs to the previous version
        shutil.rmtree(self.get_decrypted_dir(entry), ignore_errors=True)
        _replace_dir(staging_dir, self.get_submission_dir(entry))
        self.update_entry(entry)

    def save_supplement(
        self, entry: SubmissionEntry, supplement: dict, digest: str
    ) -> None:
        path = self._get_supplement_path(entry)
        if supplement:
            _write_json(path, supplement)
        else:
            path.unlink(missing_ok=True)
        self._insert('supplements', entry.id, digest)

    def save_upload(
        self,
        destination: str,
        instance_id: str,
        uuid: str,
        xml: bytes,
        files: dict[str, Path],
    ) -> EncryptedUpload:
        """
        Keep an encrypted submission until `delete_upload()`. All its files must be
        in the same folder, which is moved.
        """

        (staging_dir,) = {path.parent for path in files.values()}
        _write_json(
            staging_dir / UPLOAD_FILENAME,
            {
                'uuid': uuid,
                'xml': xml.decode(),
                'files': {name: path.name for name, path in files.items()},
            },
        )
        _replace_dir(staging_dir, self._get_upload_dir(destination, instance_id))
        return self.get_upload(destination, instance_id)

    def save_version(self, version_uid: str, version: dict) -> None:
        _write_json(self._get_version_path(version_uid), version)

    @contextmanager
    def staging_dir(self) -> Iterator[Path]:
        """
        Give an empty folder on the same disk as the final ones, and delete what
        is left of it afterwards.
        """

        with self._staging_lock:
            make_hidden_dir(self._hidden_dir)
            make_private_dir(self._staging_path)
            path = Path(tempfile.mkdtemp(dir=self._staging_path))
        try:
            yield path
        finally:
            shutil.rmtree(path, ignore_errors=True)
            # Another thread may still use it
            with self._staging_lock, suppress(OSError):
                self._staging_path.rmdir()

    def update_statuses(self, entries: Iterable[SubmissionEntry]) -> None:
        """
        Save the validation status of these submissions, and nothing else.
        """

        with self._connect() as connection:
            connection.executemany(
                'UPDATE submissions SET validation_status = ? WHERE id = ?',
                [(entry.validation_status, entry.id) for entry in entries],
            )

    def update_entry(self, entry: SubmissionEntry) -> None:
        values = asdict(entry)
        for name in JSON_COLUMNS:
            values[name] = json.dumps(values[name], ensure_ascii=False)
        placeholders = ', '.join(f':{name}' for name in values)
        with self._connect() as connection:
            connection.execute(
                f'INSERT OR REPLACE INTO submissions ({", ".join(values)}) '
                f'VALUES ({placeholders})',
                values,
            )

    def write_report(
        self,
        operation: str,
        text: str,
        name: str | None = None,
        errors: Iterable[tuple[str, str]] = (),
    ) -> tuple[Path, Path | None]:
        """
        Save what an operation did, and return the path of the file. `name` is the
        one of the project when it was not downloaded.

        `errors` are the root uuid of a submission and what went wrong with it. They
        are also saved in a CSV file, whose path is returned too if there are any.
        """

        now = datetime.now()
        path = (
            make_private_dir(self.directory / 'reports')
            / f'{now:%Y-%m-%d_%H-%M-%S}-{operation}.txt'
        )
        title = f'{operation.capitalize()}: {name or self.get_project()["name"]}'
        path.write_text(
            f'{title}\n{self.asset_uid}, {now:%Y-%m-%d %H:%M:%S}\n\n{text}\n',
            encoding='utf-8',
        )
        errors = list(errors)
        if not errors:
            return path, None

        errors_path = path.with_name(f'{path.stem}-errors.csv')
        # Excel needs the signature to read the accents
        with errors_path.open('w', encoding='utf-8-sig', newline='') as file:
            csv.writer(file).writerows([('rootUuid', 'error'), *errors])
        return path, errors_path

    def _check_pulled(self) -> None:
        if not self._project_path.exists():
            raise ProjectNotPulledError(
                f'The project {self.asset_uid} has not been downloaded to '
                f'{self._storage_dir} yet'
            )

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        connection = sqlite3.connect(self._database_path)
        connection.row_factory = sqlite3.Row
        try:
            with connection:
                yield connection
        finally:
            connection.close()

    def _insert(self, table: str, *values: str | int) -> None:
        placeholders = ', '.join('?' * len(values))
        with self._connect() as connection:
            connection.execute(
                f'INSERT OR REPLACE INTO {table} VALUES ({placeholders})', values
            )

    def _get_supplement_path(self, entry: SubmissionEntry) -> Path:
        return self.directory / 'supplements' / f'{entry.folder}.json'

    def _get_upload_dir(self, destination: str, instance_id: str) -> Path:
        # Both come from outside, and are long
        key = hashlib.sha256(f'{destination} {instance_id}'.encode()).hexdigest()[:32]
        return self._hidden_dir / 'uploads' / key

    def _get_version_path(self, version_uid: str) -> Path:
        return self._project_dir / 'versions' / f'{sanitize_filename(version_uid)}.json'

    def _reorganize(self) -> None:
        """
        Move what an older version of the application left elsewhere.

        The database goes last: as long as it is there, there is something to do.
        """

        old_path = self.directory / DATABASE_FILENAME
        with REORGANIZATION_LOCK:
            if not old_path.exists() or self._database_path.exists():
                return
            try:
                for name in ('project.json', 'versions', 'form_media'):
                    if (self.directory / name).exists():
                        make_private_dir(self._project_dir)
                        (self.directory / name).rename(self._project_dir / name)
                (self.directory / 'manifest.json').unlink(missing_ok=True)
                shutil.rmtree(self.directory / 'staging', ignore_errors=True)
                # Reading it repairs it, if the application was killed while writing
                connection = sqlite3.connect(old_path)
                try:
                    connection.execute('SELECT COUNT(*) FROM sqlite_master').fetchone()
                finally:
                    connection.close()
                make_hidden_dir(self._hidden_dir)
                old_path.rename(self._database_path)
            except (OSError, sqlite3.Error) as e:
                raise CourierError(
                    f'{self.directory} cannot be reorganized. Close the other windows '
                    f'of KoboCourier, then try again: {e}'
                ) from e


def get_attachment_filenames(attachments: list[dict]) -> dict[str, str]:
    """
    Map the uid of each attachment of a submission to its local file name.
    """

    filenames = {}
    # macOS and Windows do not tell `a.jpg` from `A.jpg`
    used_names = {SUBMISSION_FILENAME}
    for attachment in attachments:
        filename = sanitize_filename(attachment['media_file_basename'])
        if filename.casefold() in used_names:
            filename = f'{attachment["uid"]}-{filename}'
        used_names.add(filename.casefold())
        filenames[attachment['uid']] = filename
    return filenames


def _get_entry(row: sqlite3.Row) -> SubmissionEntry:
    values = dict(row)
    for name in JSON_COLUMNS:
        values[name] = json.loads(values[name])
    # SQLite has no booleans
    for column in fields(SubmissionEntry):
        if column.type is bool:
            values[column.name] = bool(values[column.name])
    return SubmissionEntry(**values)


def _replace_dir(source: Path, target: Path) -> None:
    shutil.rmtree(target, ignore_errors=True)
    make_private_dir(target.parent)
    source.rename(target)


def _write_json(path: Path, content: dict) -> None:
    make_private_dir(path.parent)
    temporary_path = path.with_suffix('.tmp')
    temporary_path.write_text(
        json.dumps(content, ensure_ascii=False, indent=2), encoding='utf-8'
    )
    temporary_path.replace(path)
