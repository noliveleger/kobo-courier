MAX_ATTEMPTS = 5
# An error 500 is seldom temporary. Waiting for each file of a project would take
# hours when its storage is down
MAX_ATTEMPTS_AFTER_CRASH = 2
# When the server answers to others in the meantime
MAX_ATTEMPTS_WHEN_BUSY = 3
MAX_RETRY_DELAY = 60
BUSY_STATUS_CODES = frozenset({502, 504})
RETRIED_STATUS_CODES = frozenset({408, 423, 425, 429, 500})
BLOCKED_MESSAGE = (
    'The server is blocking us because it gets too many requests (error {}). Wait a '
    'few minutes, lower the number of simultaneous connections, then start again'
)
TOO_BUSY_MESSAGE = (
    'The server is too busy to answer, even after several pauses. Start again later'
)
SAFE_METHODS = frozenset({'GET', 'HEAD'})

# The server lowers it when its own limit is lower
PAGE_SIZE = 1000
# The uuids go in the URL, which proxies limit to about 8 KB
ROOT_UUIDS_PER_REQUEST = 100
# Without `meta/rootUuid`: with it, the server reads the transcripts, the
# translations and the analysis of every submission of the project for each page
ATTACHMENT_FIELDS = ('_id', '_uuid', '_attachments')
SUBMISSION_FIELDS = (
    *ATTACHMENT_FIELDS,
    '_submission_time',
    '_submitted_by',
    '_validation_status',
)
# In seconds
IMPORT_POLLING_DELAY = 1
IMPORT_TIMEOUT = 300
SUPPLEMENT_SCHEMA = '20250820'

DEFAULT_MAX_CONTENT_LENGTH = 10_000_000
OPENROSA_HEADERS = {'X-OpenRosa-Version': '1.0'}
SUBMISSION_PATH = '/submission'
# The proxy answered instead of the server, or nobody did
UNKNOWN_RESULT_STATUS_CODES = frozenset({None, 502, 503, 504})
# What the server says about the project or the account, not the submission: the
# next ones would fail too
FATAL_ERRORS = {
    402: 'The owner of the project has reached the limit of their account',
    403: 'This account is not allowed to add submissions to the project',
    404: 'The server does not find the project',
    405: 'The project or the account of its owner is not active',
}
