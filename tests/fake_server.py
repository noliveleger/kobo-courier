import json
import re

import httpx

ASSET_UID = 'aFormUid'


class FakeKpi:
    """
    Answers like the endpoints of KPI that the client calls.

    The shape of the answers comes from `kpi/views/v2/data.py`,
    `kpi/renderers.py` and `kpi/serializers/v2/`.
    """

    url = 'https://kpi.example.org'

    def __init__(self, page_size=1000):
        # `None` for a server that does not know them
        self.advanced_features = None
        self.attachments = {}
        self.form_media = {}
        self.import_result = {
            'status': 'complete',
            'messages': {'created': [{'uid': ASSET_UID}]},
        }
        # Submissions that are listed, but whose XML is lost
        self.lost_ids = set()
        self.page_size = page_size
        # Pages for which the server read the supplements of the whole project
        self.supplement_reads = 0
        self.requests = []
        self.submissions = {}
        # `{root uuid: raw supplement}`
        self.supplements = {}
        self.versions = {}
        self.asset = {
            'uid': ASSET_UID,
            'name': 'Survey',
            'asset_type': 'survey',
            'content': {'survey': [], 'settings': {}},
            'deployed_version_id': 'v1',
            'deployment__active': True,
            'deployment__encrypted': False,
            'deployment__submission_count': 0,
            'files': [],
            'has_deployment': True,
            'owner__username': 'ada',
            'settings': {},
            'version_id': 'v1',
        }
        # Answers to give before the real ones
        self.failures = []

    @property
    def transport(self):
        return httpx.MockTransport(self._handle)

    def add_submission(self, submission_id, uuid, xml, attachments=None, **metadata):
        files = attachments or {}
        self.submissions[submission_id] = (
            {
                '_id': submission_id,
                '_uuid': uuid,
                'meta/rootUuid': f'uuid:{uuid}',
                '_submission_time': '2026-12-01T10:00:00',
                '_submitted_by': 'ada',
                '_validation_status': {},
                '_attachments': [
                    {
                        'uid': f'att{submission_id}x{index}',
                        'media_file_basename': filename,
                        'is_deleted': False,
                    }
                    for index, filename in enumerate(files)
                ],
                **metadata,
            },
            xml,
        )
        for index, content in enumerate(files.values()):
            self.attachments[f'att{submission_id}x{index}'] = content

    def count_requests(self, pattern):
        return sum(bool(re.search(pattern, str(r.url))) for r in self.requests)

    def _handle(self, request):
        self.requests.append(request)
        if self.failures:
            failure = self.failures.pop(0)
            if isinstance(failure, Exception):
                raise failure
            return failure

        path = request.url.path
        if request.url.host == 'storage.example.org':
            return httpx.Response(200, content=self.attachments[path.strip('/')])
        if request.headers['Authorization'] != 'Token secret':
            return httpx.Response(401, json={'detail': 'Invalid token.'})
        if path == '/me/':
            return httpx.Response(200, json={'username': 'ada'})
        if path == '/api/v2/assets/':
            return httpx.Response(200, json={'next': None, 'results': [self.asset]})
        if path == f'/api/v2/assets/{ASSET_UID}/':
            if request.method == 'PATCH':
                self.asset |= json.loads(request.content)
                self.asset['version_id'] += '+'
            return httpx.Response(200, json=self.asset)
        if path == f'/api/v2/assets/{ASSET_UID}/deployment/':
            assert (request.method == 'PATCH') == self.asset['has_deployment']
            assert json.loads(request.content)['version_id'] == self.asset['version_id']
            # See `XForm._set_encrypted_field()`
            self.asset['deployment__encrypted'] = {
                'public_key',
                'submission_url',
            } <= self.asset['content']['settings'].keys()
            self.asset['has_deployment'] = True
            return httpx.Response(200, json={})
        if path == '/api/v2/imports/':
            return httpx.Response(201, json={'uid': 'i1', 'status': 'processing'})
        if path == '/api/v2/imports/i1/':
            return httpx.Response(200, json=self.import_result)
        if path == f'/api/v2/assets/{ASSET_UID}/versions/':
            results = [{'uid': uid} for uid in self.versions]
            return httpx.Response(
                200, json={'count': len(results), 'next': None, 'results': results}
            )
        if match := re.fullmatch(r'.*/versions/(\w+)/', path):
            content = self.versions[match[1]]
            return httpx.Response(200, json={'uid': match[1], 'content': content})
        if match := re.fullmatch(r'.*/files/(\w+)/content/', path):
            return httpx.Response(200, content=self.form_media[match[1]])
        if match := re.fullmatch(r'.*/attachments/(\w+)/', path):
            if match[1] not in self.attachments:
                return httpx.Response(404, json={'detail': 'Not found.'})
            return httpx.Response(
                302, headers={'Location': f'https://storage.example.org/{match[1]}'}
            )
        if path.endswith('/advanced-features/') and self.advanced_features is not None:
            return httpx.Response(200, json=self.advanced_features)
        if match := re.fullmatch(r'.*/data/([\w-]+)/supplement/', path):
            return httpx.Response(200, json=self.supplements.get(match[1], {}))
        if match := re.fullmatch(r'.*/data/(\d+)/', path):
            if int(match[1]) in self.lost_ids:
                return httpx.Response(404, json={'detail': 'Not found.'})
            return httpx.Response(200, text=self.submissions[int(match[1])][1])
        if path == f'/api/v2/assets/{ASSET_UID}/data/':
            return self._list_submissions(request.url.params)
        return httpx.Response(404, json={'detail': 'Not found.'})

    def _get_details(self, metadata):
        # The real ones only hold the last values, but they change at the same time
        root_uuid = metadata['meta/rootUuid'].removeprefix('uuid:')
        return self.supplements.get(root_uuid, {})

    def _list_submissions(self, params):
        query = json.loads(params.get('query', '{"_id": {"$gt": 0}}'))
        ((operator, operand),) = query['_id'].items()
        matches = [
            submission
            for submission_id, submission in sorted(self.submissions.items())
            if (
                submission_id > operand
                if operator == '$gt'
                else submission_id in operand
            )
        ]
        page = matches[: min(int(params['limit']), self.page_size)]
        if params['format'] == 'json':
            fields = json.loads(params['fields']) if 'fields' in params else None
            # See `_get_submissions()` of the OpenRosa back end of KPI
            has_details = fields is None or 'meta/rootUuid' in fields
            self.supplement_reads += has_details
            results = []
            for metadata, _ in page:
                result = {
                    name: value
                    for name, value in metadata.items()
                    if fields is None or name in fields
                }
                if has_details:
                    result['_supplementalDetails'] = self._get_details(metadata)
                results.append(result)
            return httpx.Response(200, json={'count': len(matches), 'results': results})
        results = ''.join(
            re.sub(r'^<\?xml[^>]*>', '', xml)
            for metadata, xml in page
            if metadata['_id'] not in self.lost_ids
        )
        return httpx.Response(
            200,
            text='<?xml version="1.0" encoding="utf-8"?>\n'
            f'<root><count>{len(matches)}</count><results>{results}</results></root>',
        )
