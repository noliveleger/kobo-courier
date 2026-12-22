import ctypes
import json
import os
import stat
import sys
import tempfile
import threading
from pathlib import Path
from typing import Any

import platformdirs

from kobo_courier.constants import APP_NAME, FORBIDDEN_CHARACTERS_RE

# The threads of the window change the same files of the configuration
CONFIG_LOCK = threading.RLock()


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


def write_config_file(path: Path, data: Any) -> None:
    """
    Write a file of the configuration at once: whoever reads it at the same time
    gets the previous content or the new one, never a part of it.
    """

    make_private_dir(path.parent)
    # Readable by the current user only
    descriptor, temporary_path = tempfile.mkstemp(
        dir=path.parent, prefix=f'.{path.name}.', suffix='.tmp'
    )
    try:
        with os.fdopen(descriptor, 'w', encoding='utf-8') as file:
            json.dump(data, file, indent=2)
        os.replace(temporary_path, path)
    except BaseException:
        Path(temporary_path).unlink(missing_ok=True)
        raise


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
