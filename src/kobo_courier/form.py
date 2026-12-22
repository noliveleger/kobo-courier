from collections.abc import Iterator

from kobo_courier.constants import MEDIA_QUESTION_TYPES


def get_media_paths(content: dict) -> set[str]:
    """
    Return the paths of the questions that ask for a file.
    """

    return {
        '/'.join([*groups, _get_name(row)])
        for groups, row in _iterate_rows(content)
        if row['type'] in MEDIA_QUESTION_TYPES
    }


def get_question_types(content: dict) -> dict[str, str]:
    """
    Return `{path: type}`.
    """

    return {
        '/'.join([*groups, _get_name(row)]): row['type']
        for groups, row in _iterate_rows(content)
        if not row['type'].startswith('end_')
    }


def get_structure(content: dict) -> tuple:
    """
    Return what gives a meaning to the data: the questions, their types and
    the names of the choices. Two versions of a form with the same structure can
    stand for each other, even if e.g. the labels differ.
    """

    questions = tuple(
        (
            '/'.join([*groups, _get_name(row)]),
            row['type'],
            row.get('select_from_list_name'),
            row.get('kobo--matrix_list'),
        )
        for groups, row in _iterate_rows(content)
        if not row['type'].startswith('end_')
    )
    choices = frozenset(
        (choice.get('list_name'), _get_choice_name(choice))
        for choice in content.get('choices') or []
    )
    return questions, choices


def _get_choice_name(choice: dict) -> str:
    # Same precedence as KPI when it deploys the form
    return str(choice.get('$autovalue') or choice.get('name') or '')


def _get_name(row: dict) -> str:
    # Same precedence as KPI when it deploys the form
    return row.get('$autoname') or row.get('name') or ''


def _iterate_rows(content: dict) -> Iterator[tuple[list[str], dict]]:
    """
    Yield each row of the survey with the names of the groups that hold it.
    """

    groups = []
    for row in content.get('survey') or []:
        row = {**row, 'type': str(row.get('type', '')).replace(' ', '_')}
        if row['type'].startswith('end_') and groups:
            groups.pop()
        yield list(groups), row
        if row['type'].startswith('begin_'):
            groups.append(_get_name(row))
