from collections import Counter
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field, replace
from pathlib import Path

from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from kobo_courier.cancellation import Cancellation
from kobo_courier.constants import SUBMISSION_FILENAME
from kobo_courier.crypto import (
    DecryptedSubmission,
    Envelope,
    IvScheme,
    SignatureStatus,
    decrypt_submission,
    normalize_public_key,
)
from kobo_courier.exceptions import CourierError, DecryptionError, WrongKeyError
from kobo_courier.keys import KeyStore, RegisteredKey, get_fingerprint
from kobo_courier.paths import sanitize_filename
from kobo_courier.storage import ProjectStore, SubmissionEntry
from kobo_courier.xml import ensure_xml_declaration


@dataclass
class DecryptionReport:
    decrypted: int = 0
    unchanged: int = 0
    # Submissions that Briefcase cannot read, see `IvScheme.ENKETO_OVERFLOW`
    recovered: list[SubmissionEntry] = field(default_factory=list)
    # Submissions whose signature is missing or does not match
    unverified: list[SubmissionEntry] = field(default_factory=list)
    failed: list[SubmissionEntry] = field(default_factory=list)

    def __str__(self) -> str:
        lines = [
            f'{self.decrypted} submissions decrypted',
            f'{self.unchanged} submissions already decrypted',
            f'{len(self.failed)} submissions could not be decrypted',
        ]
        if self.failed:
            lines += ['', 'Not decrypted:']
            lines += [
                f'- {entry.folder} (id {entry.id}): {entry.decryption_error}'
                for entry in self.failed
            ]
        if self.unverified:
            lines += ['', 'Decrypted, but their signature could not be verified:']
            lines += [f'- {e.folder} (id {e.id})' for e in self.unverified]
        if self.recovered:
            lines += ['', 'Damaged by an old version of Enketo, and repaired:']
            lines += [f'- {e.folder} (id {e.id})' for e in self.recovered]
        return '\n'.join(lines)

    def count_problems(self) -> Counter[str]:
        """
        Return what the user has to know, with its number of submissions.
        """

        problems = Counter(
            # What follows is about a single submission, e.g. the names of its files
            f'not decrypted, {entry.decryption_error.partition(":")[0]}'
            for entry in self.failed
        )
        problems['decrypted, but the signature could not be verified'] = len(
            self.unverified
        )
        return +problems


class MissingKeyError(CourierError):

    def __init__(self, public_keys: list[str]):
        fingerprints = ', '.join(map(get_fingerprint, public_keys)) or 'unknown'
        super().__init__(
            'This project is encrypted, and its private key is not registered '
            f'(expected: {fingerprints})'
        )


def decrypt_folder(
    submission_dir: Path, private_keys: list[RSAPrivateKey], destination: Path
) -> DecryptedSubmission:
    """
    Decrypt the submission that a folder holds with whichever key opens it.
    """

    envelope = Envelope.from_xml((submission_dir / SUBMISSION_FILENAME).read_bytes())
    missing_filenames = [
        filename
        for filename in [*envelope.media_filenames, envelope.xml_filename]
        if not (submission_dir / sanitize_filename(filename)).exists()
    ]
    if missing_filenames:
        # The files are encrypted as a chain, and the signature covers them all
        raise DecryptionError(f'missing files: {", ".join(missing_filenames)}')

    for private_key in private_keys:
        try:
            return decrypt_submission(
                envelope,
                private_key,
                lambda filename: submission_dir / sanitize_filename(filename),
                destination,
            )
        except WrongKeyError:
            continue
    raise WrongKeyError('encrypted with a key that is not registered')


def decrypt_project(
    store: ProjectStore,
    key_store: KeyStore,
    get_passphrase: Callable[[RegisteredKey], str],
    on_progress: Callable[[int, int], None] | None = None,
    cancellation: Cancellation | None = None,
) -> DecryptionReport:
    """
    Decrypt the submissions of a project that are not decrypted yet.

    The keys are found by comparing the public keys of the form with those of
    the registered keys. A project without encrypted submissions needs none.
    """

    store.clear_staging_dirs()
    encrypted_entries = [entry for entry in store.get_entries() if entry.is_encrypted]
    pending_entries = [entry for entry in encrypted_entries if not entry.is_decrypted]
    report = DecryptionReport(unchanged=len(encrypted_entries) - len(pending_entries))
    if not pending_entries:
        return report

    private_keys = [
        key_store.load(key, get_passphrase)
        for key in get_registered_keys(store, key_store)
    ]
    # It may have been downloaded by an older version of the application
    store.initialize()

    for done, entry in enumerate(pending_entries, start=1):
        if cancellation:
            cancellation.check()
        try:
            _decrypt(store, entry, private_keys, report)
        except DecryptionError as e:
            failed_entry = replace(entry, decryption_error=str(e))
            store.update_entry(failed_entry)
            report.failed.append(failed_entry)
        if on_progress:
            on_progress(done, len(pending_entries))

    return report


def get_public_keys(store: ProjectStore) -> list[str]:
    """
    Return every public key the form was deployed with, most recent first.
    """

    return list(
        dict.fromkeys(
            normalize_public_key(public_key)
            for settings in _iterate_settings(store)
            if (public_key := settings.get('public_key'))
        )
    )


def get_registered_keys(
    store: ProjectStore, key_store: KeyStore
) -> list[RegisteredKey]:
    """
    Return the registered keys that the form was deployed with.
    """

    public_keys = get_public_keys(store)
    keys = [key for public_key in public_keys if (key := key_store.find(public_key))]
    if not keys:
        raise MissingKeyError(public_keys)
    return keys


def _decrypt(
    store: ProjectStore,
    entry: SubmissionEntry,
    private_keys: list[RSAPrivateKey],
    report: DecryptionReport,
) -> None:
    with store.staging_dir() as staging_dir:
        result = decrypt_folder(
            store.get_submission_dir(entry), private_keys, staging_dir
        )
        xml_path = staging_dir / SUBMISSION_FILENAME
        xml_path.write_bytes(ensure_xml_declaration(xml_path.read_bytes()))
        store.save_decrypted(entry, staging_dir, result)

    report.decrypted += 1
    if result.iv_scheme == IvScheme.ENKETO_OVERFLOW:
        report.recovered.append(entry)
    if result.signature_status != SignatureStatus.VALID:
        report.unverified.append(entry)


def _iterate_settings(store: ProjectStore) -> Iterator[dict]:
    for version in store.get_versions():
        settings = (version.get('content') or {}).get('settings') or {}
        # Very old versions hold a list
        yield from settings if isinstance(settings, list) else [settings]
