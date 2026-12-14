import sys
from pathlib import Path

# Seconds. A large project would flood the page otherwise
PROGRESS_INTERVAL = 0.1
# Only a draft may have no name
UNTITLED = 'Untitled'

FILE_TYPES = {
    'export': 'ZIP files of Enketo (*.zip)',
    'key': 'Private keys (*.pem;*.key)',
    'xlsform': 'XLSForms (*.xlsx;*.xls)',
}
# Both are made from `frontend/src/assets/icon.svg`. Windows needs its own format
ICON_PATH = Path(__file__).with_name(
    'icon.ico' if sys.platform == 'win32' else 'icon.png'
)
PAGE_PATH = Path(__file__).parent / 'dist/index.html'
# `{kind of new file: folder to suggest}`. A new key goes to the folder of the
# application, see `KeyStore.directory`
SAVED_FILES = {'error-log': Path.home() / 'Downloads'}
