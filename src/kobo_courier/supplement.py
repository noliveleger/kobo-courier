"""
The transcripts, the translations and the qualitative analysis of a submission.
KPI calls them its supplement, see `kobo/apps/subsequences/README.md` there.

Each of them has several versions, made by somebody or by a service, but a single
one counts. Only the manual ones can be sent, so the others become manual.
"""

import hashlib
import json
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import datetime
from enum import StrEnum


class Kind(StrEnum):
    """
    The end of the names of the actions of KPI, e.g. `manual_qual`. They are in the
    order to send them, because a translation needs its transcript.
    """

    TRANSCRIPT = 'transcription'
    TRANSLATION = 'translation'
    ANALYSIS = 'qual'

    @property
    def manual_action(self) -> str:
        return f'manual_{self}'


@dataclass(frozen=True)
class SupplementValue:
    question_xpath: str
    kind: Kind
    # The language of a translation, or the uuid of a question of the analysis. A
    # question only has one transcript, in any language
    key: str
    # As the API expects it
    data: dict = field(hash=False)
    is_automatic: bool = False
    # Only for the analysis
    is_verified: bool = False

    def __str__(self) -> str:
        if self.kind is Kind.ANALYSIS:
            return f'analysis of {self.question_xpath}'
        return (
            f'{self.data["language"]} {self.kind.name.lower()} of {self.question_xpath}'
        )

    @property
    def id(self) -> tuple[str, Kind, str]:
        return self.question_xpath, self.kind, self.key

    def is_same(self, other: 'SupplementValue') -> bool:
        return self._comparable_data == other._comparable_data

    @property
    def _comparable_data(self) -> tuple:
        value = self.data['value']
        if isinstance(value, list):
            value = sorted(value)
        return self.data.get('language'), value


def count_pending_values(supplement: dict) -> int:
    """
    Return the number of transcripts and translations that a service made, and that
    nobody accepted or deleted yet.
    """

    count = 0
    for (_, kind, _), versions in _group_versions(supplement).items():
        if kind is Kind.ANALYSIS:
            continue
        finished_versions = [
            version
            for _, version in versions
            if version['_data'].get('status') not in ('failed', 'in_progress')
        ]
        if finished_versions:
            version = max(finished_versions, key=_get_creation_date)
            count += not _is_deleted(version) and '_dateAccepted' not in version
    return count


def get_digest(details: dict | None) -> str:
    """
    Return what changes when the values of a submission do, or an empty string if it
    never had any. `details` is what KPI lists for each submission.
    """

    if not details:
        return ''
    content = json.dumps(details, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(content.encode()).hexdigest()


def get_values(supplement: dict) -> list[SupplementValue]:
    """
    Return the values that count, in the order to send them.
    """

    values = []
    for (question_xpath, kind, key), versions in _group_versions(supplement).items():
        selected = (
            _select_response(versions)
            if kind is Kind.ANALYSIS
            else _select_accepted(versions)
        )
        if selected is None:
            continue
        is_automatic, version = selected
        names = (
            ('uuid', 'value')
            if kind is Kind.ANALYSIS
            else ('language', 'locale', 'source_language', 'value')
        )
        values.append(
            SupplementValue(
                question_xpath,
                kind,
                key,
                {n: version['_data'][n] for n in names if n in version['_data']},
                is_automatic,
                bool(version.get('verified')),
            )
        )
    return sorted(values, key=lambda value: list(Kind).index(value.kind))


def has_value(supplement: dict, value: SupplementValue) -> bool:
    """
    Tell whether `value` is, or was, the one of a submission.
    """

    return any(
        'value' in version['_data']
        and value.is_same(
            SupplementValue(*value.id, {'language': None, **version['_data']})
        )
        for _, version in _group_versions(supplement).get(value.id, [])
    )


def was_deleted(supplement: dict, value: SupplementValue) -> bool:
    """
    Tell whether somebody deleted the value that a submission had instead of `value`.
    """

    versions = [v for _, v in _group_versions(supplement).get(value.id, [])]
    if not versions:
        return False
    version = max(versions, key=_get_creation_date)
    return _is_deleted(version) or version['_data'].get('value') in ('', [])


def _get_acceptance_date(version: dict) -> datetime:
    return datetime.fromisoformat(version['_dateAccepted'])


def _get_creation_date(version: dict) -> datetime:
    return datetime.fromisoformat(version['_dateCreated'])


def _group_versions(
    supplement: dict,
) -> dict[tuple[str, Kind, str], list[tuple[bool, dict]]]:
    """
    Return the versions of each value with whether a service made them, by
    `SupplementValue.id`.
    """

    groups = {}
    for question_xpath, kind, key, is_automatic, version in _iterate(supplement):
        group = groups.setdefault((question_xpath, kind, key), [])
        group.append((is_automatic, version))
    return groups


def _is_deleted(version: dict) -> bool:
    data = version['_data']
    if 'status' in data:
        return data['status'] == 'deleted'
    return data.get('value') is None


def _iterate(supplement: dict) -> Iterator[tuple[str, Kind, str, bool, dict]]:
    for question_xpath, actions in supplement.items():
        if question_xpath == '_version':
            continue
        for action, content in actions.items():
            maker, _, kind = action.rpartition('_')
            if kind not in Kind:
                # Made by a newer version of KPI
                continue
            groups = {'': content} if kind == Kind.TRANSCRIPT else content
            for key, group in groups.items():
                for version in group.get('_versions') or []:
                    yield question_xpath, Kind(kind), key, maker != 'manual', version


def _select_accepted(versions: list[tuple[bool, dict]]) -> tuple[bool, dict] | None:
    """
    Return the last version that was accepted, unless one was deleted after it. The
    manual ones are always accepted.
    """

    accepted_versions = [
        item
        for item in versions
        if '_dateAccepted' in item[1] and not _is_deleted(item[1])
    ]
    if not accepted_versions:
        return None
    selected = max(accepted_versions, key=lambda item: _get_acceptance_date(item[1]))
    if any(
        _is_deleted(version)
        and _get_creation_date(version) > _get_acceptance_date(selected[1])
        for _, version in versions
    ):
        return None
    return selected


def _select_response(versions: list[tuple[bool, dict]]) -> tuple[bool, dict] | None:
    """
    Return the last response to a question of the analysis, unless it is empty.
    """

    finished_versions = [item for item in versions if 'value' in item[1]['_data']]
    if not finished_versions:
        return None
    selected = max(finished_versions, key=lambda item: _get_creation_date(item[1]))
    return None if selected[1]['_data']['value'] in (None, '', []) else selected
