import hashlib
import json
import os
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import keyring
import keyring.errors
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from kobo_courier.constants import KEYRING_SERVICE
from kobo_courier.crypto import (
    generate_key_pair,
    get_public_key_text,
    load_private_key,
    normalize_public_key,
)
from kobo_courier.exceptions import (
    KeyMismatchError,
    KeyStoreError,
    PassphraseError,
)
from kobo_courier.paths import (
    CONFIG_LOCK,
    make_private_dir,
    sanitize_filename,
    write_config_file,
)


@dataclass(frozen=True)
class RegisteredKey:
    """
    Where a private key is, and the public key that tells which projects use it.
    """

    name: str
    path: str
    public_key: str
    # The ones known to use it, `{<KPI URL>/<uid>: name}`. It is only there to be
    # shown: the public key of the form is what tells which key a project needs
    projects: dict[str, str] = field(default_factory=dict)

    @property
    def fingerprint(self) -> str:
        return get_fingerprint(self.public_key)


class KeyStore:
    """
    The private keys the user told the application about.

    Only their location is saved. A key is never copied, so it stays under the
    protection that the user chose for it, e.g. an encrypted USB drive. Its
    passphrase can be saved, in the keyring of the operating system.
    """

    def __init__(self, config_dir: Path):
        self._path = config_dir / 'keys.json'
        # Where the keys that the application creates go, unless the user chooses
        self.directory = config_dir / 'keys'

    def add(
        self,
        path: Path,
        name: str | None = None,
        passphrase: str | None = None,
        public_key: str | None = None,
    ) -> RegisteredKey:
        """
        Register the private key at `path`, in place of the one that has the
        same public key, if any. It is refused when it does not go with
        `public_key`.
        """

        with CONFIG_LOCK:
            try:
                pem = path.read_bytes()
            except OSError as e:
                raise KeyStoreError(f'{path} cannot be read: {e.strerror}') from e

            private_key = load_private_key(pem, passphrase)
            key = RegisteredKey(
                name=name or path.stem,
                path=str(path.resolve()),
                public_key=get_public_key_text(private_key.public_key()),
            )
            if public_key and key.public_key != normalize_public_key(public_key):
                raise KeyMismatchError(f'{path} does not belong with this public key')
            if previous_key := self.find(key.public_key):
                key = replace(key, projects=previous_key.projects)
            others = [k for k in self.get_all() if k.public_key != key.public_key]
            if any(other.name == key.name for other in others):
                raise KeyStoreError(f'Another key is already called {key.name!r}')
            self._save([*others, key])
            return key

    def create(
        self,
        path: Path | None = None,
        name: str | None = None,
        passphrase: str | None = None,
    ) -> RegisteredKey:
        """
        Create a private key at `path`, or in the folder of the application, with its
        public key next to it, and register it. An existing file is never replaced.
        """

        with CONFIG_LOCK:
            if path is None:
                if not name:
                    raise KeyStoreError('A new key needs a name')
                path = self.get_new_path(name)
            name = name or path.stem
            if any(key.name == name for key in self.get_all()):
                raise KeyStoreError(f'Another key is already called {name!r}')

            private_pem, public_pem = generate_key_pair(passphrase)
            public_key_path = get_public_key_path(path)
            if public_key_path.exists():
                raise KeyStoreError(f'{public_key_path} already exists')
            if not path.parent.exists():
                make_private_dir(path.parent)
            _write_new_file(path, private_pem, 0o600)
            _write_new_file(public_key_path, public_pem, 0o644)
            return self.add(path, name, passphrase)

    def get_new_path(self, name: str) -> Path:
        """
        Return where a key called `name` would be created in the folder of the
        application: a file that does not exist yet.
        """

        stem = sanitize_filename(name) or 'private-key'
        path = self.directory / f'{stem}.pem'
        number = 2
        while path.exists() or get_public_key_path(path).exists():
            path = self.directory / f'{stem}-{number}.pem'
            number += 1
        return path

    def find(self, public_key: str) -> RegisteredKey | None:
        public_key = normalize_public_key(public_key)
        return next((k for k in self.get_all() if k.public_key == public_key), None)

    def get_all(self) -> list[RegisteredKey]:
        try:
            keys = json.loads(self._path.read_text(encoding='utf-8'))
        except FileNotFoundError:
            return []
        return [RegisteredKey(**key) for key in keys]

    def link(self, public_key: str, project_url: str, project_name: str) -> None:
        """
        Remember that a project uses the key, if it is registered.
        """

        with CONFIG_LOCK:
            key = self.find(public_key)
            if key is None or key.projects.get(project_url) == project_name:
                return
            linked_key = replace(
                key, projects={**key.projects, project_url: project_name}
            )
            self._save([linked_key if k == key else k for k in self.get_all()])

    def load(
        self, key: RegisteredKey, get_passphrase: Callable[[RegisteredKey], str]
    ) -> RSAPrivateKey:
        """
        Return the private key, asking for its passphrase only when it has one that
        is not saved.
        """

        try:
            pem = Path(key.path).read_bytes()
        except OSError as e:
            raise KeyStoreError(
                f'The private key {key.name!r} is not at {key.path} anymore. Plug in '
                'its drive, or add it again from its new location'
            ) from e
        try:
            return load_private_key(pem)
        except PassphraseError:
            pass
        if passphrase := _get_saved_passphrase(key):
            try:
                return load_private_key(pem, passphrase)
            except PassphraseError:
                # The passphrase of the file was changed since
                _delete_passphrase(key)
        return load_private_key(pem, get_passphrase(key))

    def remove(self, name: str) -> None:
        """
        Forget the key and its passphrase. Its file is left untouched.
        """

        with CONFIG_LOCK:
            keys = self.get_all()
            others = [k for k in keys if k.name != name]
            if len(others) == len(keys):
                raise KeyStoreError(f'There is no key called {name!r}')
            for key in keys:
                if key.name == name:
                    _delete_passphrase(key)
            self._save(others)

    def save_passphrase(self, key: RegisteredKey, passphrase: str) -> None:
        """
        Save the passphrase in the keyring, so that `load()` does not ask for it.
        """

        try:
            keyring.set_password(KEYRING_SERVICE, key.fingerprint, passphrase)
        except keyring.errors.KeyringError as e:
            raise KeyStoreError(
                f'The passphrase could not be saved in the system keyring ({e}). It '
                'will be asked for each time'
            ) from e

    def _save(self, keys: list[RegisteredKey]) -> None:
        write_config_file(self._path, [asdict(key) for key in keys])


def get_fingerprint(public_key: str) -> str:
    """
    Return a short form of the public key for the user to compare.
    """

    digest = hashlib.sha256(normalize_public_key(public_key).encode()).hexdigest()
    return ':'.join(digest[i : i + 4] for i in range(0, 16, 4))


def get_public_key_path(private_key_path: Path) -> Path:
    return private_key_path.with_name(f'{private_key_path.stem}-public.pem')


def _delete_passphrase(key: RegisteredKey) -> None:
    try:
        keyring.delete_password(KEYRING_SERVICE, key.fingerprint)
    except keyring.errors.KeyringError:
        # Most of the time, it was never saved
        pass


def _get_saved_passphrase(key: RegisteredKey) -> str | None:
    try:
        return keyring.get_password(KEYRING_SERVICE, key.fingerprint)
    except keyring.errors.KeyringError:
        # No keyring, or the user did not let the application read it
        return None


def _write_new_file(path: Path, content: bytes, mode: int) -> None:
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    except FileExistsError as e:
        raise KeyStoreError(f'{path} already exists') from e
    except OSError as e:
        raise KeyStoreError(f'{path} cannot be written: {e.strerror}') from e
    with os.fdopen(descriptor, 'wb') as f:
        f.write(content)
