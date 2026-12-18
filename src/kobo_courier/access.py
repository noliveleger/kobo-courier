from urllib.parse import urlsplit

from kobo_courier.constants import ANONYMOUS_USERNAME


def can_edit_submissions(project: dict, username: str) -> bool:
    return _is_allowed(project, username, 'change_submissions')


def can_view_submissions(project: dict, username: str) -> bool:
    return _is_allowed(project, username, 'view_submissions')


def can_validate_submissions(project: dict, username: str) -> bool:
    # It has to see them too, to find the ones to change
    return _is_allowed(project, username, 'validate_submissions') and _is_allowed(
        project, username, 'view_submissions'
    )


def get_encrypt_refusal(project: dict, username: str) -> str | None:
    """
    Return why the user cannot change and deploy a project, if so.
    """

    if not _is_allowed(project, username, 'change_asset'):
        return 'your account is not allowed to change it'
    if get_status(project) == 'archived':
        return 'it is archived'
    # It must be empty, see `check_can_be_encrypted()`
    if project['has_deployment'] and not _is_allowed(
        project, username, 'view_submissions'
    ):
        return 'your account cannot see all its submissions, it may not be empty'
    return None


def get_pull_refusal(project: dict, username: str) -> str | None:
    """
    Return why the user cannot download the submissions of a project, if so.
    """

    if get_status(project) == 'draft':
        return 'it is a draft, it never had submissions'
    # With `partial_submissions`, the server only gives the ones they may see
    if not _is_allowed(project, username, 'view_submissions', 'partial_submissions'):
        return 'your account is not allowed to see its submissions'
    return None


def get_push_refusal(project: dict, username: str, is_copy: bool = False) -> str | None:
    """
    Return why the user cannot send submissions to a project, if so.

    A copy may be a draft, when its first transfer was interrupted very early. The
    next one deploys it.
    """

    status = get_status(project)
    if status == 'draft' and not is_copy:
        return 'it is a draft, deploy it first'
    if status == 'archived':
        return 'it is archived'
    if not _is_allowed(project, username, 'add_submissions'):
        return 'your account is not allowed to add submissions'
    return None


def get_status(project: dict) -> str:
    """
    Return `draft`, `deployed` or `archived`, as KPI calls them.
    """

    if not project['has_deployment']:
        return 'draft'
    return 'deployed' if project['deployment__active'] else 'archived'


def _get_codenames(project: dict, username: str) -> set[str]:
    """
    Return the permissions that KPI lists for a user, and the ones of everybody.
    """

    # Only in the answer about a single project
    codenames = {
        permission['codename']
        for permission in project.get('effective_permissions') or []
    }
    for assignment in project.get('permissions') or []:
        if _get_last_segment(assignment['user']) in (username, ANONYMOUS_USERNAME):
            codenames.add(_get_last_segment(assignment['permission']))
    return codenames


def _get_last_segment(url: str) -> str:
    return urlsplit(url).path.rstrip('/').rsplit('/', 1)[-1]


def _is_allowed(project: dict, username: str, *codenames: str) -> bool:
    """
    Tell whether a user has one of these permissions.
    """

    if project['owner__username'] == username:
        return True
    listed_codenames = _get_codenames(project, username)
    if listed_codenames & set(codenames):
        return True

    # The admins of an organization and the superusers have rights that KPI does not
    # list: they get a project, or the number of its submissions, although no
    # permission says why. The server decides for them
    can_count = (
        project['has_deployment']
        and project['deployment__submission_count'] is not None
    )
    return not listed_codenames or (
        can_count and 'view_submissions' not in listed_codenames
    )
