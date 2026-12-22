import re

APP_NAME = 'kobo-courier'

# Requests to the server at the same time
DEFAULT_THREADS = 4
MAX_THREADS = 32

# `{name: (KPI URL, OpenRosa URL)}`
PUBLIC_SERVERS = {
    'global': ('https://kf.kobotoolbox.org', 'https://kc.kobotoolbox.org'),
    'eu': ('https://eu.kobotoolbox.org', 'https://kc-eu.kobotoolbox.org'),
}

# Characters that Windows refuses in file names, plus the path separators of
# every platform
FORBIDDEN_CHARACTERS_RE = re.compile(r'[<>:"/\\|?*\x00-\x1f]')

MEDIA_QUESTION_TYPES = frozenset(
    {'audio', 'audit', 'background-audio', 'file', 'image', 'video'}
)

# `__version__`, `_version_`, `_version__001`... Same as `FUZZY_VERSION_RE` in
# formpack
VERSION_FIELD_RE = re.compile(r'__?version__?(\d{3})?')

# Of the environment variables that give the API tokens to automated tasks. The name of
# the account follows, e.g. `KOBO_COURIER_TOKEN_WORK`
TOKEN_VARIABLE_PREFIX = 'KOBO_COURIER_TOKEN_'

ANONYMOUS_USERNAME = 'AnonymousUser'

ENKETO_META_FILENAME = 'meta.json'

# Not the one of the API tokens: a key and an account can have the same name
KEYRING_SERVICE = f'{APP_NAME} private keys'
DEFAULT_KEY_NAME = 'private-key'

SUBMISSION_FILENAME = 'submission.xml'
# AES-256
AES_KEY_SIZE = 32
CHUNK_SIZE = 1024 * 1024
# Of the keys that the application creates: about 128 bits of security, as much as
# NIST asks for after 2030
RSA_KEY_SIZE = 3072
# The one of the instructions of KoboToolbox, so most forms have it
MIN_RSA_KEY_SIZE = 2048
# scrypt, which protects a private key with its passphrase. OWASP recommends one of
# N = 2^17 with p = 1, or N = 2^14 with p = 5, which costs as much. The second one
# takes 16 MiB, so OpenSSL can still read the key: it refuses more than 32 MiB
SCRYPT_COST = 2**14
SCRYPT_BLOCK_SIZE = 8
SCRYPT_PARALLELIZATION = 5
SCRYPT_SALT_SIZE = 16
# DER encoding of the object identifiers of a private key that scrypt protects, see
# RFC 7914
PBES2_OID = bytes.fromhex('06092a864886f70d01050d')
SCRYPT_OID = bytes.fromhex('06092b06010401da47040b')
AES_256_CBC_OID = bytes.fromhex('060960864801650304012a')
DER_INTEGER = 0x02
DER_OCTET_STRING = 0x04
DER_SEQUENCE = 0x30
PEM_LINE_LENGTH = 64
ENCRYPTED_SUFFIX = '.enc'
# Those of the envelopes of Collect and Enketo
ENVELOPE_NAMESPACE = 'http://opendatakit.org/submissions'
OPENROSA_NAMESPACE = 'http://openrosa.org/xforms'

HELP = """
Encrypt KoboToolbox projects, and decrypt, download or copy their submissions.

[bold]Getting started[/bold]

\b
1. Add your account. Its API token is in KoboToolbox, under
   Account settings > Security. It is asked for, and not shown.
   [cyan]kobo-courier accounts add work --server eu[/cyan]
2. Find the UID of your project.
   [cyan]kobo-courier projects[/cyan]

[bold]To encrypt a project[/bold]

\b
From an XLSForm, which creates the project on your account, or from a project that
has no submissions yet. It asks for your keys, and can create them.
   [cyan]kobo-courier encrypt path/to/MyForm.xlsx[/cyan]

[bold]To decrypt its submissions[/bold]

\b
Say once where its private key is, unless this application created it. Then the
same command gets the new submissions each time, and decrypts them in ./storage.
   [cyan]kobo-courier keys add path/to/MyPrivateKey.pem \\
       --project aBcDeFgHiJkLmNoPqRsTuV[/cyan]
   [cyan]kobo-courier decrypt aBcDeFgHiJkLmNoPqRsTuV[/cyan]

[bold]To download a project that is not encrypted[/bold]

\b
   [cyan]kobo-courier download aBcDeFgHiJkLmNoPqRsTuV[/cyan]

[bold]To copy a project to another account or server[/bold]

\b
It creates the same project there, with all the versions of its form.
   [cyan]kobo-courier copy aBcDeFgHiJkLmNoPqRsTuV --to-account work[/cyan]

[bold]To upload a ZIP file exported by Enketo[/bold]

\b
   [cyan]kobo-courier upload path/to/MyForm.zip[/cyan]

[bold]With several accounts[/bold]

\b
   [cyan]kobo-courier accounts use work[/cyan]

[bold]If a server is slow, or can do more[/bold]

\b
   [cyan]kobo-courier servers set eu --threads 8[/cyan]

[cyan]kobo-courier help COMMAND[/cyan] gives the options of a command.
"""
NO_UPDATE_HINT = 'To go on with what is on this computer, use `--no-update`'
UID_LENGTH = 22
TYPER_SETTINGS = {'help_option_names': ['-h', '--help']}

# How often to look whether the user wants to stop, in seconds
CHECK_INTERVAL = 0.2
# Seconds to leave to a server that is too busy. They double each time
FIRST_PAUSE = 30
MAX_PAUSE = 300
# Pauses in a row that may change nothing
MAX_USELESS_PAUSES = 5
# Requests that have to go well before the server gets one more at the same time
RECOVERY_COUNT = 50

DATABASE_FILENAME = 'courier.sqlite3'
JSON_COLUMNS = ('files', 'missing_files', 'deleted_files')
DATABASE_SCHEMA = """
CREATE TABLE IF NOT EXISTS submissions (
    id INTEGER PRIMARY KEY,
    uuid TEXT NOT NULL,
    root_uuid TEXT NOT NULL,
    folder TEXT NOT NULL UNIQUE,
    submission_time TEXT NOT NULL,
    submitted_by TEXT NOT NULL,
    validation_status TEXT NOT NULL,
    is_encrypted INTEGER NOT NULL,
    files TEXT NOT NULL,
    missing_files TEXT NOT NULL,
    deleted_files TEXT NOT NULL,
    is_deleted INTEGER NOT NULL,
    signature_status TEXT,
    iv_scheme TEXT,
    decryption_error TEXT
);
-- What was sent to other projects. `destination` is `<KPI URL>/<asset uid>`
CREATE TABLE IF NOT EXISTS copied_versions (
    destination TEXT NOT NULL,
    version_uid TEXT NOT NULL,
    copy_uid TEXT NOT NULL,
    PRIMARY KEY (destination, version_uid)
);
CREATE TABLE IF NOT EXISTS copies (destination TEXT PRIMARY KEY);
CREATE TABLE IF NOT EXISTS deliveries (
    destination TEXT NOT NULL,
    submission_id INTEGER NOT NULL,
    uuid TEXT NOT NULL,
    PRIMARY KEY (destination, submission_id)
);
-- The transcripts, the translations and the analysis, see `get_digest()`
CREATE TABLE IF NOT EXISTS supplements (
    submission_id INTEGER PRIMARY KEY,
    digest TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS supplement_deliveries (
    destination TEXT NOT NULL,
    submission_id INTEGER NOT NULL,
    digest TEXT NOT NULL,
    PRIMARY KEY (destination, submission_id)
);
CREATE TABLE IF NOT EXISTS status_deliveries (
    destination TEXT NOT NULL,
    submission_id INTEGER NOT NULL,
    status TEXT NOT NULL,
    PRIMARY KEY (destination, submission_id)
);
-- The edits that were being sent, to carry on if the answer never came
CREATE TABLE IF NOT EXISTS edits (
    destination TEXT NOT NULL,
    submission_id INTEGER NOT NULL,
    uuid TEXT NOT NULL,
    replaced_uuid TEXT NOT NULL,
    PRIMARY KEY (destination, submission_id)
);
-- The submissions that the server failed on, to send them last the next time
CREATE TABLE IF NOT EXISTS failures (
    destination TEXT NOT NULL,
    submission_id INTEGER NOT NULL,
    PRIMARY KEY (destination, submission_id)
);
"""
# `{type of file: folder}`
PROJECT_FILE_DIRS = {'form_media': 'form_media', 'map_layer': 'map_layers'}
UPLOAD_FILENAME = 'upload.json'

XLSFORM_SUFFIXES = ('.xls', '.xlsx')
