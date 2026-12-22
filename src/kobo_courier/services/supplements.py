"""
Transfer of the transcripts, the translations and the qualitative analysis.
"""

import threading
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass, field

from kobo_courier.access import can_edit_submissions
from kobo_courier.exceptions import ApiError
from kobo_courier.form import get_question_types
from kobo_courier.services.constants import (
    DISABLED_REFUSAL,
    ENCRYPTED_REFUSAL,
    FAILED_SUPPLEMENTS_MESSAGE,
    KEPT_SUPPLEMENTS_MESSAGE,
    OLD_PULL_REFUSAL,
    SERVER_FAILURE_STATUS_CODES,
    SUPPLEMENT_NAMES,
    VALUE_ERROR_STATUS_CODES,
)
from kobo_courier.services.destination import Destination
from kobo_courier.services.failures import FailureCounter
from kobo_courier.storage import ProjectStore, SubmissionEntry
from kobo_courier.supplement import (
    Kind,
    SupplementValue,
    count_pending_values,
    get_values,
    has_value,
    was_deleted,
)

# `{(question, kind): languages, or questions of the analysis}`
type _Features = dict[tuple[str, Kind], list[dict]]


@dataclass
class SupplementsReport:
    # Number of submissions that got something
    submissions: int = 0
    # `{what it is: count}`, for each value
    sent: Counter = field(default_factory=Counter)
    # The ones among them that a service made
    automatic: int = 0
    # Left out because nobody accepted them
    unreviewed: int = 0
    # Why nothing could be sent
    refusal: str | None = None
    # Submissions that `refusal` is about
    refused: int = 0
    # `{submission: reasons}`
    failed: dict[str, list[str]] = field(default_factory=dict)
    # Submissions whose values were changed in the project that receives them
    kept: dict[str, list[str]] = field(default_factory=dict)

    @property
    def is_complete(self) -> bool:
        # The others can be solved
        return not self.failed and self.refusal in (
            None,
            DISABLED_REFUSAL,
            ENCRYPTED_REFUSAL,
            # It may have none
            OLD_PULL_REFUSAL,
        )

    @property
    def is_disabled(self) -> bool:
        return self.refusal == DISABLED_REFUSAL

    def __str__(self) -> str:
        lines = []
        if self.submissions:
            counts = ', '.join(
                f'{self.sent[kind]} {name}'
                for kind, name in SUPPLEMENT_NAMES.items()
                if self.sent[kind]
            )
            lines.append(f'Added to {self.submissions} submissions: {counts}')
        if self.automatic:
            lines.append(
                f'{self.automatic} of them were made by a service. They are manual '
                'now, the project does not know it anymore'
            )
        if self.unreviewed:
            lines.append(
                f'{self.unreviewed} automatic transcripts or translations left out, '
                'because nobody accepted them. Review them, then copy the project '
                'again'
            )
        if self.refusal:
            submissions = f' of {self.refused} submissions' if self.refused else ''
            lines.append(
                f'The transcripts, translations and analysis{submissions} were not '
                f'uploaded: {self.refusal}'
            )
        for title, details in (
            (FAILED_SUPPLEMENTS_MESSAGE, self.failed),
            (KEPT_SUPPLEMENTS_MESSAGE, self.kept),
        ):
            if details:
                lines += ['', f'{title}:']
                for name, reasons in sorted(details.items()):
                    lines += [f'- {name}', *(f'    {reason}' for reason in reasons)]
        return '\n'.join(lines)

    def count_warnings(self) -> dict[str, int]:
        """
        Return the same as `PushReport.count_warnings()`.
        """

        warnings = {}
        if self.refusal:
            message = (
                'the transcripts, translations and analysis were not uploaded, '
                f'{self.refusal}'
            )
            warnings[message] = self.refused
        if self.automatic:
            message = (
                f'{self.automatic} transcripts, translations or responses were made by '
                'a service. They are manual now, the project does not know it anymore'
            )
            warnings[message] = 0
        if self.unreviewed:
            message = (
                f'{self.unreviewed} automatic transcripts or translations left out, '
                'because nobody accepted them'
            )
            warnings[message] = 0
        if self.kept:
            warnings[KEPT_SUPPLEMENTS_MESSAGE] = len(self.kept)
        return warnings


class SupplementSender:
    """
    Sends what was added to the submissions after they were collected.

    Everything becomes manual, since the server does not accept the results of a
    service. What the project has already is never overwritten, unless it comes
    from here. Several threads can share an instance, once `prepare()` was called.
    """

    def __init__(self, store: ProjectStore, destination: Destination):
        self._counter = FailureCounter()
        self._destination = destination
        self._digests = store.get_supplement_digests()
        self.report = SupplementsReport(
            refusal=OLD_PULL_REFUSAL if store.has_old_pull() else None,
            unreviewed=count_unreviewed_values(store),
        )
        self._lock = threading.Lock()
        # `{(question, kind): why the server refuses its values}`
        self._refusals: dict[tuple[str, Kind], str] = {}
        self._project_features = _get_manual_features(
            store.get_project().get('courier_advanced_features') or []
        )
        self._store = store
        self._text_paths: set[str] = set()

    def prepare(self, entries: list[SubmissionEntry], is_encrypted: bool) -> bool:
        """
        Enable what the values of `entries` need, and return whether they can be sent.
        """

        destination = self._destination
        needed_features = self._get_needed_features(entries)
        if not (entries or needed_features):
            if is_encrypted:
                # There is nothing to update then
                self.report.refusal = None
            return False
        if refusal := get_supplements_refusal(destination, is_encrypted):
            if entries:
                self.report.refusal = refusal
                self.report.refused = len(entries)
            return False

        types = get_question_types(destination.asset['content'])
        self._text_paths = {path for path, type_ in types.items() if type_ == 'text'}
        features = {
            (feature['question_xpath'], feature['action']): feature
            for feature in destination.kpi.get_advanced_features(destination.asset_uid)
        }
        for (path, kind), params in needed_features.items():
            feature = features.get((path, kind.manual_action))
            try:
                self._enable(path, kind, params, feature)
            except ApiError as e:
                if e.status_code not in VALUE_ERROR_STATUS_CODES:
                    raise
                self._refusals[path, kind] = str(e)
        return True

    def send(self, entry: SubmissionEntry) -> None:
        """
        Send the values of a submission, which the project must already have. What
        goes wrong with this submission only is in the report.
        """

        supplement = self._store.get_supplement(entry)
        destination = self._destination
        sent_values, failures, kept = [], [], []
        has_server_failed = False
        try:
            current_supplement = destination.kpi.get_supplement(
                destination.asset_uid, entry.root_uuid
            )
        except ApiError as e:
            if e.status_code not in VALUE_ERROR_STATUS_CODES:
                raise
            failures.append(str(e))
            has_server_failed = e.status_code in SERVER_FAILURE_STATUS_CODES
        else:
            current_values = {v.id: v for v in get_values(current_supplement)}
            # Questions with another transcript, that our translations do not match
            foreign_paths = set()
            for value in get_values(supplement):
                current_value = current_values.get(value.id)
                is_same = current_value is not None and current_value.is_same(value)
                if not is_same and (
                    _was_changed(value, current_value, supplement, current_supplement)
                    or value.kind is Kind.TRANSLATION
                    and value.question_xpath in foreign_paths
                ):
                    if value.kind is Kind.TRANSCRIPT:
                        foreign_paths.add(value.question_xpath)
                    kept.append(self._describe(value))
                    continue
                try:
                    if self._send_value(
                        entry, value, current_value if is_same else None
                    ):
                        sent_values.append(value)
                except ApiError as e:
                    if e.status_code not in VALUE_ERROR_STATUS_CODES:
                        raise
                    failures.append(f'{self._describe(value)}: {e}')
                    has_server_failed |= e.status_code in SERVER_FAILURE_STATUS_CODES

        with self._lock:
            report = self.report
            report.submissions += bool(sent_values)
            report.sent.update(value.kind for value in sent_values)
            report.automatic += sum(value.is_automatic for value in sent_values)
            if failures:
                report.failed[entry.folder] = failures
            if kept:
                report.kept[entry.folder] = kept
        if not failures:
            self._store.add_supplement_delivery(
                destination.key, entry, self._digests[entry.id]
            )
        if has_server_failed:
            self._store.add_failure(destination.key, entry)
        self._counter.add(has_server_failed)

    def _describe(self, value: SupplementValue) -> str:
        if value.kind is Kind.ANALYSIS:
            for question in self._project_features.get(value.id[:2], []):
                if question['uuid'] == value.key:
                    labels = question['labels']
                    label = labels.get('_default') or next(iter(labels.values()), '')
                    return f'{value}, {label!r}'
        return str(value)

    def _enable(
        self, path: str, kind: Kind, params: list[dict], feature: dict | None
    ) -> None:
        destination = self._destination
        if feature is None:
            destination.kpi.add_advanced_feature(
                destination.asset_uid, path, kind.manual_action, params
            )
            return
        merged_params = (
            _merge_questions(feature['params'], params)
            if kind is Kind.ANALYSIS
            else _merge_languages(feature['params'], params)
        )
        if merged_params != feature['params']:
            destination.kpi.update_advanced_feature(
                destination.asset_uid, feature['uid'], merged_params
            )

    def _get_needed_features(self, entries: list[SubmissionEntry]) -> _Features:
        """
        Return all the languages and questions of the original project for a copy,
        and only the ones that are used for another project.
        """

        project_features = self._project_features
        used_keys: dict[tuple[str, Kind], set[str]] = {}
        for entry in entries:
            for value in get_values(self._store.get_supplement(entry)):
                used_keys.setdefault((value.question_xpath, value.kind), set()).add(
                    value.data['uuid' if value.kind is Kind.ANALYSIS else 'language']
                )

        features = (
            dict(project_features) if self._store.is_copy(self._destination.key) else {}
        )
        for (path, kind), keys in used_keys.items():
            if kind is Kind.ANALYSIS:
                needed_params = [
                    question
                    for question in project_features.get((path, kind), [])
                    if question['uuid'] in keys
                ]
            else:
                needed_params = [{'language': key} for key in sorted(keys)]
            if (path, kind) not in features:
                features[path, kind] = needed_params
            elif kind is not Kind.ANALYSIS:
                features[path, kind] = _merge_languages(
                    features[path, kind], needed_params
                )
        return {key: params for key, params in features.items() if params}

    def _send_value(
        self,
        entry: SubmissionEntry,
        value: SupplementValue,
        current_value: SupplementValue | None,
    ) -> bool:
        """
        Return whether anything was sent. `current_value` is the same one, if the
        project has it already.
        """

        destination = self._destination

        def _update(data: dict) -> None:
            destination.kpi.update_supplement(
                destination.asset_uid, entry.root_uuid, value, data
            )

        if refusal := self._refusals.get((value.question_xpath, value.kind)):
            raise ApiError(refusal, 400)
        if current_value is None:
            data = value.data
            if value.question_xpath not in self._text_paths:
                # The server knows it from the transcript, and refuses it
                data = {k: v for k, v in data.items() if k != 'source_language'}
            _update(data)
        is_verification_missing = value.is_verified and not (
            current_value and current_value.is_verified
        )
        if is_verification_missing:
            # Never in the same request as the value
            _update({'uuid': value.key, 'verified': True})
        return current_value is None or is_verification_missing


def count_unreviewed_values(store: ProjectStore) -> int:
    """
    Return the number of automatic transcripts and translations that nobody accepted.
    """

    digests = store.get_supplement_digests()
    return sum(
        count_pending_values(store.get_supplement(entry))
        for entry in store.get_entries()
        if entry.id in digests and not entry.is_deleted
    )


def get_nothing_to_send_reason(store: ProjectStore) -> str:
    """
    Return why `get_pending_supplements()` found nothing for another project.
    """

    if store.has_old_pull():
        return OLD_PULL_REFUSAL
    if get_pending_supplements(store, ''):
        return 'the other project already has them'
    if count_unreviewed_values(store):
        return 'they are automatic, and nobody accepted them yet'
    return 'this project has none'


def get_pending_supplements(
    store: ProjectStore, destination_key: str
) -> list[SubmissionEntry]:
    """
    Return the submissions that have transcripts, translations or analysis which
    were not sent yet, or which changed since.
    """

    digests = store.get_supplement_digests()
    deliveries = store.get_supplement_deliveries(destination_key)
    return [
        entry
        for entry in store.get_entries()
        if not entry.is_deleted
        and entry.id in digests
        and deliveries.get(entry.id) != digests[entry.id]
        and get_values(store.get_supplement(entry))
    ]


def get_supplements_refusal(destination: Destination, is_encrypted: bool) -> str | None:
    """
    Return why a project cannot get transcripts, translations and analysis, if so.
    """

    if is_encrypted:
        # It could not read them, and they would reveal what was said
        return ENCRYPTED_REFUSAL
    if not can_edit_submissions(destination.asset, destination.kpi.get_username()):
        return 'your account is not allowed to edit the submissions of the project'
    try:
        destination.kpi.get_advanced_features(destination.asset_uid)
    except ApiError as e:
        if e.status_code != 404:
            raise
        return 'the version of KoboToolbox on this server is too old'
    return None


def _get_manual_features(features: Iterable[dict]) -> _Features:
    """
    Return what the manual actions need to hold the results of all of them.
    """

    manual_features = {}
    for feature in features:
        maker, _, name = feature['action'].rpartition('_')
        if name not in Kind:
            continue
        kind = Kind(name)
        key = (feature['question_xpath'], kind)
        if kind is not Kind.ANALYSIS:
            languages = [{'language': p['language']} for p in feature['params']]
            manual_features[key] = _merge_languages(
                manual_features.get(key, []), languages
            )
        elif maker == 'manual':
            # The automatic one only refers to these questions
            manual_features[key] = feature['params']
    return manual_features


def _merge_languages(current: list[dict], added: list[dict]) -> list[dict]:
    return [*current, *(language for language in added if language not in current)]


def _merge_questions(current: list[dict], added: list[dict]) -> list[dict]:
    """
    Add questions, and choices to the ones that exist. All the current ones are
    returned too, otherwise the server hides them.
    """

    added_questions = {question['uuid']: question for question in added}
    merged_questions = []
    for question in current:
        added_question = added_questions.pop(question['uuid'], {})
        choices = question.get('choices') or []
        choice_uuids = {choice['uuid'] for choice in choices}
        missing_choices = [
            choice
            for choice in added_question.get('choices') or []
            if choice['uuid'] not in choice_uuids
        ]
        merged_questions.append(
            {**question, 'choices': [*choices, *missing_choices]}
            if missing_choices
            else question
        )
    return [*merged_questions, *added_questions.values()]


def _was_changed(
    value: SupplementValue,
    current_value: SupplementValue | None,
    supplement: dict,
    current_supplement: dict,
) -> bool:
    """
    Tell whether somebody changed `value` in the project that receives it, instead
    of in the original one.
    """

    if current_value is None:
        return was_deleted(current_supplement, value)
    # It is safe to replace a previous version of the original
    return not has_value(supplement, current_value)
