import pytest

from kobo_courier.access import (
    get_encrypt_refusal,
    get_pull_refusal,
    get_push_refusal,
)


@pytest.mark.parametrize(
    'codenames,everybody_codenames,allowed',
    [
        (['view_asset'], [], ''),
        (['view_asset', 'view_submissions'], [], 'pull'),
        (['view_asset', 'partial_submissions'], [], 'pull'),
        (['view_asset', 'add_submissions'], [], 'push'),
        (['change_asset', 'view_submissions'], [], 'encrypt pull'),
        # It may look empty although it is not
        (['change_asset'], [], ''),
        (['change_asset', 'partial_submissions'], [], 'pull'),
        # The form accepts anonymous submissions, or its data is public
        (['view_asset'], ['view_asset', 'add_submissions'], 'push'),
        (['view_asset'], ['view_asset', 'view_submissions'], 'pull'),
        # The admins of an organization have no permission of their own
        ([], [], 'encrypt pull push'),
    ],
)
def test_permissions(codenames, everybody_codenames, allowed):
    project = _get_project(
        permissions=[
            *(_assign('ada', codename) for codename in codenames),
            *(_assign('AnonymousUser', codename) for codename in everybody_codenames),
            *(_assign('bob', codename) for codename in ('add_submissions', 'other')),
        ]
    )
    assert _get_allowed(project, 'ada') == allowed
    assert _get_allowed(project, 'bob') == 'encrypt pull push'

    # What the answer about a single project says
    del project['permissions']
    project['effective_permissions'] = [
        {'codename': codename} for codename in codenames + everybody_codenames
    ]
    assert _get_allowed(project, 'ada') == allowed


def test_permissions_that_are_not_listed():
    """
    An admin may also have permissions of their own, which say less than what they
    can do. KPI tells them the number of submissions anyway.
    """

    project = _get_project(
        deployment__submission_count=3, permissions=[_assign('ada', 'view_asset')]
    )
    assert _get_allowed(project, 'ada') == 'encrypt pull push'
    # The count of a draft is 0 for everybody
    project |= {'deployment__submission_count': 0, 'has_deployment': False}
    assert get_encrypt_refusal(project, 'ada')
    project['permissions'].append(_assign('ada', 'change_asset'))
    assert get_encrypt_refusal(project, 'ada') is None


def test_archived_project():
    project = _get_project(deployment__active=False)
    # Its submissions can still be read
    assert _get_allowed(project, 'bob') == 'pull'
    assert get_encrypt_refusal(project, 'bob') == 'it is archived'


def _assign(username, codename):
    # With this argument, KPI adds it to the addresses that it returns
    return {
        'user': f'https://kf.example.org/api/v2/users/{username}/?format=json',
        'permission': f'https://kf.example.org/api/v2/permissions/{codename}/'
        '?format=json',
    }


def _get_allowed(project, username):
    refusals = {
        'encrypt': get_encrypt_refusal(project, username),
        'pull': get_pull_refusal(project, username),
        'push': get_push_refusal(project, username),
    }
    return ' '.join(name for name, refusal in refusals.items() if not refusal)


def _get_project(**fields):
    return {
        'deployment__active': True,
        'deployment__submission_count': None,
        'has_deployment': True,
        'owner__username': 'bob',
        **fields,
    }
