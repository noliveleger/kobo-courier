import json
import unicodedata
from collections.abc import Collection, Iterator
from dataclasses import dataclass, field
from itertools import batched
from pathlib import Path
from typing import Any

import httpx
from lxml import etree

from kobo_courier.api.client import ApiClient, get_mimetype
from kobo_courier.api.constants import (
    ATTACHMENT_FIELDS,
    IMPORT_POLLING_DELAY,
    IMPORT_TIMEOUT,
    PAGE_SIZE,
    ROOT_UUIDS_PER_REQUEST,
    SUBMISSION_FIELDS,
    SUPPLEMENT_SCHEMA,
)
from kobo_courier.exceptions import ApiError, AuthenticationError
from kobo_courier.supplement import SupplementValue, get_digest
from kobo_courier.xml import get_child_text, get_local_name, parse_xml


@dataclass(frozen=True)
class SubmissionSummary:
    """
    What tells whether a submission changed since it was downloaded.
    """

    id: int
    # An edit gives a new one to the submission, unlike `root_uuid`
    uuid: str
    root_uuid: str
    validation_status: str
    # It may change alone, so it is compared apart
    supplement_digest: str = field(default='', compare=False)


class KpiClient(ApiClient):
    """
    Client of the KPI API v2.
    """

    def add_advanced_feature(
        self, asset_uid: str, question_xpath: str, action: str, params: list[dict]
    ) -> None:
        """
        Enable the transcripts, the translations or the analysis of a question.
        """

        self._request(
            f'/api/v2/assets/{asset_uid}/advanced-features/',
            method='POST',
            json={
                'question_xpath': question_xpath,
                'action': action,
                'params': params,
            },
        )

    def count_submissions(self, asset_uid: str) -> int:
        return self._get_json(f'/api/v2/assets/{asset_uid}/data/', {'limit': 1})[
            'count'
        ]

    def create_project(self, name: str, settings: dict) -> str:
        """
        Create a draft without any question and return its uid.
        """

        return self._request(
            '/api/v2/assets/',
            method='POST',
            json={'asset_type': 'survey', 'name': name, 'settings': settings},
        ).json()['uid']

    def deploy(self, asset: dict, is_new: bool) -> None:
        """
        Deploy the current version of a project. An archived one stays archived.
        """

        self._request(
            f'/api/v2/assets/{asset["uid"]}/deployment/',
            method='POST' if is_new else 'PATCH',
            json={
                'active': is_new or asset['deployment__active'],
                'version_id': asset['version_id'],
            },
        )

    def download_attachment(
        self,
        asset_uid: str,
        submission_id: int,
        attachment_uid: str,
        destination: Path,
    ) -> None:
        """
        Stream an attachment to `destination`.
        """

        # The URL is built here rather than read from the submission, so that the
        # token cannot be sent to another server
        path = (
            f'/api/v2/assets/{asset_uid}/data/{submission_id}'
            f'/attachments/{attachment_uid}/'
        )

        self._download(path, destination)

    def download_project_file(
        self, asset_uid: str, file_uid: str, destination: Path
    ) -> None:
        """
        Stream a file of the project, e.g. an image of the form, to `destination`.
        """

        self._download(
            f'/api/v2/assets/{asset_uid}/files/{file_uid}/content/', destination
        )

    def get_advanced_features(self, asset_uid: str) -> list[dict]:
        """
        Return the languages of the transcripts and of the translations, and the
        questions of the analysis. Older servers answer with an error 404.
        """

        return self._get_json(f'/api/v2/assets/{asset_uid}/advanced-features/')

    def get_asset(self, asset_uid: str) -> dict:
        return self._get_json(f'/api/v2/assets/{asset_uid}/')

    def get_attachment_names(self, asset_uid: str, root_uuid: str) -> set[str] | None:
        """
        Return the names of the files of a submission, or `None` if the account cannot
        see it.
        """

        try:
            payload = self._get_json(
                f'/api/v2/assets/{asset_uid}/data/',
                {
                    'query': json.dumps({'meta/rootUuid': f'uuid:{root_uuid}'}),
                    'fields': json.dumps(ATTACHMENT_FIELDS),
                    'limit': 1,
                },
            )
        except ApiError as e:
            if e.status_code not in (403, 404):
                raise
            return None
        if not payload['results']:
            return None
        attachments = payload['results'][0].get('_attachments') or []
        return {
            unicodedata.normalize('NFC', attachment['media_file_basename'])
            for attachment in attachments
            if not attachment.get('is_deleted')
        }

    def get_submissions(self, asset_uid: str, ids: list[int]) -> list[dict]:
        """
        Return the submissions of `ids` that still exist, sorted by id, with what
        `SUBMISSION_FIELDS` names.
        """

        submissions = []
        while ids:
            payload = self._get_json(
                f'/api/v2/assets/{asset_uid}/data/',
                {
                    'query': json.dumps({'_id': {'$in': ids}}),
                    'fields': json.dumps(SUBMISSION_FIELDS),
                    'sort': json.dumps({'_id': 1}),
                    'limit': len(ids),
                },
            )
            submissions += payload['results']
            if len(payload['results']) >= payload['count']:
                break
            if not payload['results']:
                raise ApiError('The server returned an incomplete list of submissions')
            # The server has a lower limit, ask for the rest
            last_id = payload['results'][-1]['_id']
            ids = [submission_id for submission_id in ids if submission_id > last_id]
        return submissions

    def get_submissions_xml(
        self, asset_uid: str, submissions: list[dict]
    ) -> dict[int, bytes]:
        """
        Return the XML of each submission, by id, without the ones that the server lost
        or that are unreadable.

        One submission that is lost or malformed spoils the whole page. Each half is
        then asked for, and so on, rather than every submission on its own.
        """

        ids = [submission['_id'] for submission in submissions]
        nodes = self._get_xml_nodes(asset_uid, ids)
        # The XML does not hold the id of the submissions. Both formats are
        # sorted by id, which is only reliable when none is missing
        if (
            nodes is not None
            and len(nodes) == len(submissions)
            and all(
                _has_uuid(node, submission['_uuid'])
                for node, submission in zip(nodes, submissions)
            )
        ):
            return {
                submission_id: etree.tostring(node, encoding='utf-8', with_tail=False)
                for submission_id, node in zip(ids, nodes)
            }
        # There is nothing to find in the halves of an empty page
        if len(ids) > 1 and nodes != []:
            middle = len(ids) // 2
            return {
                **self.get_submissions_xml(asset_uid, submissions[:middle]),
                **self.get_submissions_xml(asset_uid, submissions[middle:]),
            }

        xml_by_id = {}
        for submission_id in ids:
            try:
                response = self._request(
                    f'/api/v2/assets/{asset_uid}/data/{submission_id}/',
                    {'format': 'xml'},
                )
                parse_xml(response.content)
            except ApiError as e:
                if e.status_code != 404:
                    raise
            except etree.XMLSyntaxError:
                continue
            else:
                xml_by_id[submission_id] = response.content
        return xml_by_id

    def get_supplement(self, asset_uid: str, root_uuid: str) -> dict:
        """
        Return every version of the transcripts, of the translations and of the
        analysis of a submission. `_supplementalDetails` only holds the last values,
        without what tells which ones are automatic or accepted.
        """

        return self._get_json(
            f'/api/v2/assets/{asset_uid}/data/{root_uuid}/supplement/'
        )

    def get_username(self) -> str:
        """
        Return the user that the token belongs to.
        """

        username = self._get_json('/me/').get('username')
        if not username:
            raise AuthenticationError('The server did not accept the API token')
        return username

    def get_version(self, asset_uid: str, version_uid: str) -> dict:
        return self._get_json(f'/api/v2/assets/{asset_uid}/versions/{version_uid}/')

    def import_xlsform(self, path: Path) -> str:
        """
        Create a draft from an XLSForm and return its uid.
        """

        task = self._request(
            '/api/v2/imports/',
            method='POST',
            data={'library': 'false', 'name': path.name},
            files={'file': (path.name, path.read_bytes())},
        ).json()

        for _ in range(IMPORT_TIMEOUT // IMPORT_POLLING_DELAY):
            if task['status'] in ('complete', 'error'):
                break
            self._wait(IMPORT_POLLING_DELAY)
            task = self._get_json(f'/api/v2/imports/{task["uid"]}/')
        else:
            raise ApiError('The server is still reading the form, look at it later')

        messages = task.get('messages') or {}
        if task['status'] == 'error':
            raise ApiError(f'The server refused the form: {messages.get("error")}')
        return messages['created'][0]['uid']

    def iterate_deployed_versions(self, asset_uid: str) -> Iterator[dict]:
        """
        Yield the summary of each deployed version, newest first.
        """

        return self._iterate_pages(
            f'/api/v2/assets/{asset_uid}/versions/', {'deployed': 'True'}
        )

    def iterate_projects(self) -> Iterator[dict]:
        """
        Yield the projects the user has access to.
        """

        return self._iterate_pages(
            '/api/v2/assets/', {'q': 'asset_type:survey', 'limit': 100}
        )

    def iterate_submission_summaries(
        self, asset_uid: str, root_uuids: Collection[str] | None = None
    ) -> Iterator[SubmissionSummary]:
        """
        Yield a summary of every submission, or only of the ones of `root_uuids` that
        the project has.
        """

        if root_uuids is None:
            yield from self._iterate_summaries(asset_uid, {})
            return
        for batch in batched(sorted(root_uuids), ROOT_UUIDS_PER_REQUEST):
            query = {'meta/rootUuid': {'$in': [f'uuid:{uuid}' for uuid in batch]}}
            yield from self._iterate_summaries(asset_uid, query)

    def _iterate_summaries(
        self, asset_uid: str, query: dict
    ) -> Iterator[SubmissionSummary]:
        """
        Yield a summary of the submissions of `query`, sorted by id.

        Each page starts after the last id of the previous one. With an offset,
        submissions deleted in the meantime would shift the others, and some
        would be skipped.
        """

        last_id = 0
        while True:
            payload = self._get_json(
                f'/api/v2/assets/{asset_uid}/data/',
                {
                    # `_supplementalDetails` is always there
                    'fields': json.dumps(
                        ['_id', '_uuid', 'meta/rootUuid', '_validation_status']
                    ),
                    'query': json.dumps({**query, '_id': {'$gt': last_id}}),
                    'sort': json.dumps({'_id': 1}),
                    'limit': PAGE_SIZE,
                },
            )
            yield from (get_summary(result) for result in payload['results'])
            if len(payload['results']) >= payload['count']:
                return
            if not payload['results']:
                raise ApiError('The server returned an incomplete list of submissions')
            last_id = payload['results'][-1]['_id']

    def update_advanced_feature(
        self, asset_uid: str, feature_uid: str, params: list[dict]
    ) -> None:
        """
        Add languages, or replace the questions of the analysis: KPI hides the ones
        that `params` does not have.
        """

        self._request(
            f'/api/v2/assets/{asset_uid}/advanced-features/{feature_uid}/',
            method='PATCH',
            json={'params': params},
        )

    def update_asset(self, asset_uid: str, changes: dict) -> dict:
        """
        Change some fields of a project, and return it.
        """

        return self._request(
            f'/api/v2/assets/{asset_uid}/', method='PATCH', json=changes
        ).json()

    def update_supplement(
        self, asset_uid: str, root_uuid: str, value: SupplementValue, data: dict
    ) -> None:
        """
        Add a version of `value` to a submission, or mark it as verified.

        The server reads the whole supplement then writes it back, without any lock:
        two requests at once on the same submission would lose one of the changes.
        """

        self._request(
            f'/api/v2/assets/{asset_uid}/data/{root_uuid}/supplement/',
            method='PATCH',
            # At worst, the history has the same version twice
            is_repeatable=True,
            json={
                '_version': SUPPLEMENT_SCHEMA,
                value.question_xpath: {value.kind.manual_action: data},
            },
        )

    def update_validation_statuses(
        self, asset_uid: str, ids: list[int], status: str
    ) -> None:
        """
        Give the same validation status to several submissions, or remove it if
        `status` is empty.
        """

        self._request(
            f'/api/v2/assets/{asset_uid}/data/validation_statuses/',
            method='PATCH' if status else 'DELETE',
            is_repeatable=True,
            # KPI wants the status in both cases
            json={'payload': {'submission_ids': ids, 'validation_status.uid': status}},
        )

    def upload_project_file(self, asset_uid: str, file: dict, path: Path) -> None:
        """
        Add a file that the form uses, or a layer of the map, to a project. `file` is
        what the original server says of it. One that comes from a URL is not
        uploaded, the server downloads it by itself.
        """

        metadata = file['metadata']
        body = {
            'data': {
                # The name of the layer, for a map
                'description': file.get('description') or 'default',
                'file_type': file['file_type'],
            }
        }
        if redirect_url := metadata.get('redirect_url'):
            body['data']['metadata'] = json.dumps({'redirect_url': redirect_url})
        else:
            filename = metadata['filename']
            body['data']['metadata'] = json.dumps({'filename': filename})
            body['files'] = {
                'content': (filename, path.read_bytes(), get_mimetype(filename))
            }
        self._request(f'/api/v2/assets/{asset_uid}/files/', method='POST', **body)

    def _download(self, path: str, destination: Path) -> None:
        def _save(response: httpx.Response) -> None:
            with destination.open('wb') as f:
                for chunk in response.iter_bytes():
                    self.cancellation.check()
                    f.write(chunk)
                    self.on_transfer(len(chunk))

        self._request(path, on_response=_save)

    def _get_json(self, path: str, params: dict[str, Any] | None = None) -> Any:
        response = self._request(path, {'format': 'json', **(params or {})})
        try:
            return response.json()
        except ValueError as e:
            raise ApiError(
                f'{self._client.base_url.host} did not answer with JSON. Check that '
                'it is the address of a KPI server'
            ) from e

    def _get_xml_nodes(
        self, asset_uid: str, ids: list[int]
    ) -> list[etree._Element] | None:
        """
        Return the submissions of `ids` in XML, without the ones that the server lost,
        or `None` if their page is unreadable.
        """

        response = self._request(
            f'/api/v2/assets/{asset_uid}/data/',
            {
                'format': 'xml',
                'query': json.dumps({'_id': {'$in': ids}}),
                'limit': len(ids),
            },
        )
        try:
            return _get_result_nodes(response.content)
        except etree.XMLSyntaxError:
            return None

    def _iterate_pages(self, path: str, params: dict[str, Any]) -> Iterator[dict]:
        start = 0
        while True:
            payload = self._get_json(path, {**params, 'start': start})
            yield from payload['results']
            start += len(payload['results'])
            if not payload['next'] or not payload['results']:
                return


def get_summary(submission: dict) -> SubmissionSummary:
    uuid = submission['_uuid']
    return SubmissionSummary(
        id=submission['_id'],
        uuid=uuid,
        root_uuid=submission.get('meta/rootUuid', uuid).removeprefix('uuid:'),
        validation_status=(submission.get('_validation_status') or {}).get('uid', ''),
        supplement_digest=get_digest(submission.get('_supplementalDetails')),
    )


def _get_result_nodes(content: bytes) -> list[etree._Element]:
    """
    Return the submissions of a page in XML.
    """

    for node in parse_xml(content):
        if get_local_name(node) == 'results':
            return [child for child in node if get_local_name(child)]
    return []


def _has_uuid(node: etree._Element, uuid: str) -> bool:
    """
    Tell whether the XML is the one of the submission called `uuid`. Very old
    submissions hold no `instanceID`: there is nothing to compare then.
    """

    instance_id = get_child_text(node, 'meta', 'instanceID') or node.get('instanceID')
    return instance_id is None or instance_id.removeprefix('uuid:') == uuid
