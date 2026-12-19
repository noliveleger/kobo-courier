import hashlib
import json
import os
import re
from collections.abc import Callable
from dataclasses import asdict, dataclass, field, replace
from pathlib import Path

import keyring
import keyring.errors
from cryptography.hazmat.primitives.asymmetric.rsa import RSAPrivateKey

from kobo_courier.constants import DEFAULT_KEY_NAME, KEYRING_SERVICE
from kobo_courier.crypto import (
    generate_key_pair,
    get_public_key_text,
    load_private_key,
    normalize_public_key,
)
from kobo_courier.exceptions import (
    DecryptionError,
    KeyMismatchError,
    KeyStoreError,
    MissingKeyFileError,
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

    @property
    def has_file(self) -> bool:
        """
        Tell whether the private key is still there, e.g. its drive is plugged in.
        """

        return os.path.isfile(self.path)


class KeyStore:
    """
    The private keys the user told the application about.

    Only their location is saved. A key is never copied, so it stays under the
    protection that the user chose for it, e.g. an encrypted USB drive. Its
    passphrase goes to the keyring of the operating system if the user wants.
    Otherwise it is forgotten with this object.
    """

    def __init__(self, config_dir: Path):
        self._path = config_dir / 'keys.json'
        # The ones that are not in the keyring, `{fingerprint of the key: passphrase}`
        self._passphrases: dict[str, str] = {}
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
                name=check_key_name(name) if name else get_default_key_name(path),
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
            if name:
                name = check_key_name(name)
            elif path is None:
                raise KeyStoreError('A new key needs a name')
            else:
                name = get_default_key_name(path)
            path = path or self.get_new_path(name)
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

        stem = sanitize_filename(name) or DEFAULT_KEY_NAME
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

    def get_files(self, key: RegisteredKey) -> list[Path]:
        """
        Return the files that hold the key: the private one, then the public one that
        may be next to it. There is none if the private key is not there anymore.
        """

        path = Path(key.path)
        try:
            private_key = load_private_key(path.read_bytes())
        except (OSError, DecryptionError):
            return []
        except PassphraseError:
            # Nobody is asked for it only to know which key it is
            pass
        else:
            if get_public_key_text(private_key.public_key()) != key.public_key:
                return []

        public_key_path = get_public_key_path(path)
        try:
            public_key = public_key_path.read_text(encoding='utf-8')
        except (OSError, UnicodeDecodeError):
            return [path]
        if normalize_public_key(public_key) != key.public_key:
            return [path]
        return [path, public_key_path]

    def get_passphrase(self, key: RegisteredKey) -> str | None:
        return self._passphrases.get(key.fingerprint) or _get_saved_passphrase(key)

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
        is not known.
        """

        try:
            pem = Path(key.path).read_bytes()
        except OSError as e:
            raise MissingKeyFileError(
                f'The private key {key.name!r} is not at {key.path} anymore. Plug in '
                'its drive, or add it again from its new location'
            ) from e
        try:
            return load_private_key(pem)
        except PassphraseError:
            pass
        if passphrase := self.get_passphrase(key):
            try:
                return load_private_key(pem, passphrase)
            except PassphraseError:
                # The passphrase of the file was changed since
                self._forget_passphrase(key)
        return load_private_key(pem, get_passphrase(key))

    def remove(self, name: str, with_files: bool = False) -> None:
        """
        Forget the key and its passphrase. Its files are left untouched, unless
        `with_files`. The key is not forgotten if they cannot be deleted.
        """

        with CONFIG_LOCK:
            keys = self.get_all()
            key = next((k for k in keys if k.name == name), None)
            if key is None:
                raise KeyStoreError(f'There is no key called {name!r}')
            if with_files:
                self._delete_files(key)
            self._forget_passphrase(key)
            self._save([k for k in keys if k != key])

    def set_passphrase(
        self, key: RegisteredKey, passphrase: str, is_saved: bool
    ) -> None:
        """
        Keep the passphrase, so that `load()` does not ask for it: in the keyring if
        `is_saved`. Otherwise, the one that the keyring may have is deleted.
        """

        self._forget_passphrase(key)
        self._passphrases[key.fingerprint] = passphrase
        if not is_saved:
            return
        try:
            keyring.set_password(KEYRING_SERVICE, key.fingerprint, passphrase)
        except keyring.errors.KeyringError as e:
            raise KeyStoreError(
                f'The passphrase could not be saved in the system keyring ({e}). It '
                'will be asked for again the next time'
            ) from e
        del self._passphrases[key.fingerprint]

    def unlink(self, name: str, asset_uid: str) -> None:
        """
        Forget that a project uses the key, e.g. once its form has a key that the
        user does not have.
        """

        with CONFIG_LOCK:
            keys = self.get_all()
            key = next((k for k in keys if k.name == name), None)
            if key is None:
                raise KeyStoreError(f'There is no key called {name!r}')
            projects = {
                url: project_name
                for url, project_name in key.projects.items()
                if url.rsplit('/', 1)[-1] != asset_uid
            }
            if projects == key.projects:
                raise KeyStoreError(f'The key {name!r} is not used by {asset_uid}')
            unlinked_key = replace(key, projects=projects)
            self._save([unlinked_key if k == key else k for k in keys])

    def _delete_files(self, key: RegisteredKey) -> None:
        paths = self.get_files(key)
        if not paths:
            raise MissingKeyFileError(
                f'The private key {key.name!r} is not at {key.path} anymore'
            )
        # The private one comes last: without the other one, the key still works
        for path in reversed(paths):
            try:
                path.unlink()
            except OSError as e:
                raise KeyStoreError(f'{path} cannot be deleted: {e.strerror}') from e

    def _forget_passphrase(self, key: RegisteredKey) -> None:
        self._passphrases.pop(key.fingerprint, None)
        _delete_saved_passphrase(key)

    def _save(self, keys: list[RegisteredKey]) -> None:
        write_config_file(self._path, [asdict(key) for key in keys])


def check_key_name(name: str) -> str:
    """
    Return the name without the spaces around it. It cannot have any inside, so that
    it can be typed in a command without quotes.
    """

    name = name.strip()
    if not name:
        raise KeyStoreError('A key needs a name')
    if re.search(r'\s', name):
        raise KeyStoreError(
            f'The name of a key cannot have spaces, e.g. {_replace_spaces(name)!r}'
        )
    return name


def get_default_key_name(path: Path) -> str:
    """
    Return the name of a key whose name was not chosen: the one of its file, with
    hyphens in place of the spaces.
    """

    return suggest_key_name(path.stem)


def get_fingerprint(public_key: str) -> str:
    """
    Return a short form of the public key for the user to compare.
    """

    digest = hashlib.sha256(normalize_public_key(public_key).encode()).hexdigest()
    return ':'.join(digest[i : i + 4] for i in range(0, 16, 4))


def get_public_key_path(private_key_path: Path) -> Path:
    return private_key_path.with_name(f'{private_key_path.stem}-public.pem')


def suggest_key_name(text: str) -> str:
    """
    Return a name for a key that comes from `text`, e.g. the title of a form.
    """

    return _replace_spaces(text.strip()) or DEFAULT_KEY_NAME


def _delete_saved_passphrase(key: RegisteredKey) -> None:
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


def _replace_spaces(text: str) -> str:
    return re.sub(r'\s+', '-', text)


def _write_new_file(path: Path, content: bytes, mode: int) -> None:
    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
    except FileExistsError as e:
        raise KeyStoreError(f'{path} already exists') from e
    except OSError as e:
        raise KeyStoreError(f'{path} cannot be written: {e.strerror}') from e
    with os.fdopen(descriptor, 'wb') as f:
        f.write(content)
