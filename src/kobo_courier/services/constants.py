from kobo_courier.supplement import Kind

# The server failed, or was too busy several times in a row. The request may be right
SERVER_FAILURE_STATUS_CODES = frozenset({500, 502, 504})
MAX_FAILURES = 10
FAILURES_WINDOW_SIZE = 100

# Submissions asked for in each request
PULL_BATCH_SIZE = 200
# The server does not give this file or cannot read it. Any other error means that it
# is unavailable, so the download has to stop
FILE_ERROR_STATUS_CODES = SERVER_FAILURE_STATUS_CODES | {400, 403, 404, 410}
# It cannot list these submissions. They are for the next download
LIST_ERROR_STATUS_CODES = SERVER_FAILURE_STATUS_CODES | {400}

# The server refuses this file of the form, or failed on it. `push_project()` tries
# again
PROJECT_FILE_ERROR_STATUS_CODES = SERVER_FAILURE_STATUS_CODES | {400, 413}
ADDED_PROJECT_FILES_MESSAGE = (
    'Added to the project, which did not have them. Redeploy it in KoboToolbox: '
    'Collect and Enketo only get them then'
)
FAILED_PROJECT_FILES_MESSAGE = (
    'Files of the form or the map that the project could not get. Add them in its '
    'settings'
)

# The server refuses this submission, but may accept the next ones. Any other
# error stops everything
SUBMISSION_ERROR_STATUS_CODES = frozenset({400, 413})
# The submission to replace was deleted, or edited by somebody else
REPLACED_STATUS_CODES = frozenset({404, 410})
CARRY_ON_MESSAGE = (
    'To carry on, upload them again to the same project: what is already there is '
    'left out'
)
DROPPED_FILES_MESSAGE = (
    'Files lost, because the server deletes the ones of the questions that are '
    'neither in the current form nor in the version of the submission'
)
DRAFTS_MESSAGE = (
    'Uploaded, although they are drafts: nobody checked that they are complete, and '
    'they may hold data of hidden questions. Delete them from Enketo, the server '
    'refuses to receive them again once they are finalized'
)
EDITED_MESSAGE = 'edited since it was uploaded, the project keeps the previous data'
EDITED_ENCRYPTED_MESSAGE = (
    f'{EDITED_MESSAGE}: the submissions of an encrypted project cannot be edited'
)
EDITED_REFUSED_MESSAGE = (
    f'{EDITED_MESSAGE}: your account is not allowed to edit its submissions'
)
EDITED_TWICE_MESSAGE = (
    'edited here and in the project since it was uploaded. The project keeps its own '
    'data, choose which one is right'
)
EDITED_HIDDEN_MESSAGE = (
    f'{EDITED_MESSAGE}: your account cannot see the submissions of the project'
)
OTHER_VERSION_MESSAGE = (
    'the project already has another version of this submission, which was not '
    'uploaded from here. It keeps its own data, choose which one is right'
)
EDITED_DELETED_MESSAGE = (
    'edited since it was uploaded, but the project does not have it anymore'
)
FORCED_VERSION_MESSAGE = (
    'Uploaded with the current version of the form, because they do not say which one '
    'they were collected with. The files of the questions that this version does not '
    'have are lost'
)
LOST_HISTORY_MESSAGE = (
    'Their data may be wrong or hidden: they were edited with several versions of '
    'the form, and the server only remembers the one they were collected with'
)
LOST_SUBMISSIONS_MESSAGE = (
    'Missing from the file, although Enketo lists them. They may still be in the '
    'browser'
)
MISSING_FILES_MESSAGE = (
    'Uploaded without some of their files, which could not be obtained'
)
MISSING_PROJECT_FILES_MESSAGE = (
    'The form or the map use these files, which could not be downloaded. Add them '
    'to the project, in its settings'
)
PAIRED_DATA_MESSAGE = (
    'The form uses the data of other projects, through these files. Connect these '
    'projects to the new one, it does not work without them'
)
NOT_ALL_FILES_MESSAGE = (
    'the project already has this submission, but not all its files. Delete it from '
    'the project, then upload it again'
)
UNCHECKED_FILES_MESSAGE = (
    'Already there, but your account cannot see whether the project has all their '
    'files'
)
UNKNOWN_ROOT_UUID_MESSAGE = (
    'Error: they were edited, but their original uuid is unknown. Uploaded with '
    'their current one, they are duplicates if the original was uploaded too'
)
UNVERIFIED_SIGNATURE_MESSAGE = 'Uploaded, but their signature could not be verified'
# The other warnings are about nothing that this transfer lost
ERROR_MESSAGES = frozenset(
    {DROPPED_FILES_MESSAGE, LOST_SUBMISSIONS_MESSAGE, UNKNOWN_ROOT_UUID_MESSAGE}
)
# They are about files of the form, which the user has to know, not submissions
PROJECT_FILES_MESSAGES = frozenset(
    {
        ADDED_PROJECT_FILES_MESSAGE,
        FAILED_PROJECT_FILES_MESSAGE,
        MISSING_PROJECT_FILES_MESSAGE,
        PAIRED_DATA_MESSAGE,
    }
)
# The others are only in the report
MAX_SHOWN_FILES = 5

# The server reads all the submissions of a request at once
STATUSES_BATCH_SIZE = 200
STATUSES_ERROR_STATUS_CODES = SERVER_FAILURE_STATUS_CODES | {400}
FAILED_STATUSES_MESSAGE = 'Validation statuses that could not be uploaded'
KEPT_STATUSES_MESSAGE = (
    'Validation statuses that were changed in the project, which keeps its own one'
)
STATUS_NAMES = {
    '': 'none',
    'validation_status_approved': 'approved',
    'validation_status_not_approved': 'not approved',
    'validation_status_on_hold': 'on hold',
}

DISABLED_REFUSAL = 'the option was off'
OLD_PULL_REFUSAL = (
    'update the project first. It was downloaded with an older version of '
    'KoboCourier, which left them out'
)
ENCRYPTED_REFUSAL = 'the project is encrypted, so it cannot hold them'
FAILED_SUPPLEMENTS_MESSAGE = (
    'Transcripts, translations and analysis that could not be uploaded'
)
KEPT_SUPPLEMENTS_MESSAGE = (
    'Transcripts, translations and analysis that were changed in the project, which '
    'keeps its own'
)
SUPPLEMENT_NAMES = {
    Kind.TRANSCRIPT: 'transcripts',
    Kind.TRANSLATION: 'translations',
    Kind.ANALYSIS: 'responses to the analysis questions',
}
# The server refuses this value, but may accept the next ones
VALUE_ERROR_STATUS_CODES = SERVER_FAILURE_STATUS_CODES | {400, 404}
