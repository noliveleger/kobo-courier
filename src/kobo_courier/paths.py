import ctypes
import os
import stat
import sys
from pathlib import Path

import platformdirs

from kobo_courier.constants import APP_NAME, FORBIDDEN_CHARACTERS_RE


def get_config_dir() -> Path:
    """
    Return the folder of the account list and the key registry.
    """

    if custom_dir := os.environ.get('KOBO_COURIER_CONFIG_DIR'):
        return Path(custom_dir)
    return platformdirs.user_config_path(APP_NAME, appauthor=False)


def get_storage_dir() -> Path:
    """
    Return the folder of the downloaded submissions, `storage` in the current
    folder unless told otherwise.
    """

    if custom_dir := os.environ.get('KOBO_COURIER_STORAGE_DIR'):
        return Path(custom_dir)
    return Path.cwd() / 'storage'


def make_hidden_dir(path: Path) -> Path:
    """
    Create `path`, whose name starts with a dot, and return it.
    """

    if not path.is_dir():
        make_private_dir(path)
        if sys.platform == 'win32':
            # The dot means nothing there
            attributes = path.stat().st_file_attributes | stat.FILE_ATTRIBUTE_HIDDEN
            ctypes.windll.kernel32.SetFileAttributesW(str(path), attributes)
    return path


def make_private_dir(path: Path) -> Path:
    """
    Create `path`, readable by the current user only, and return it.
    """

    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    return path


def sanitize_filename(name: str) -> str:
    """
    Return `name` as a file name that cannot leave its folder.

    Names come from the server or from the content of a submission, so neither
    can be trusted.
    """

    sanitized = FORBIDDEN_CHARACTERS_RE.sub('_', name).rstrip(' .')
    return sanitized or '_'
