import json
import re
from collections import defaultdict

import httpx
from lxml import etree

from kobo_courier.form import get_media_paths, get_question_types

COPY_UID = 'aCopyUid'
FORMHUB_UUID = 'formhub-uuid'
MAX_CONTENT_LENGTH = 1000


class FakeDestination:
    """
    A KPI and OpenRosa server that receives a project and its submissions.

    It does what `create_instance()` of KPI does: it recognizes duplicates, deletes
    the files of unknown questions and discards `meta/formVersions`.
    """

    url = 'https://other.example.org'

    def __init__(self):
        self.asset = {
            'uid': COPY_UID,
            'name': 'Copy',
            'asset_type': 'survey',
            'content': {},
            'deployment__active': True,
            'deployment__encrypted': False,
            'deployment__submission_count': 0,
            'deployment__uuid': FORMHUB_UUID,
            'deployed_version_id': None,
            'has_deployment': False,
            'owner__username': 'ada',
            'version_id': 'x0',
        }
        # `{uid: feature}`, `None` for a server that does not know them
        self.advanced_features = {}
        # Answers to give before the real ones to the submissions, the deployments
        # and the files of the form
        self.failures = []
        self.deployment_failures = []
        self.file_failures = []
        self.dates_count = 0
        self.file_descriptions = []
        self.form_media = {}
        self.map_layers = {}
        # `{instanceID: uid}`
        self.statuses = {}
        # `(method, status, number of submissions)` of each change
        self.status_changes = []
        # Whether the account can see the submissions
        self.is_data_visible = True
        # Number of requests that sent something
        self.posts_count = 0
        # Names of the files of each request
        self.posted_files = []
        # Lists of submissions that were asked for, with their query
        self.queries = []
        # `{instanceID: {'xml': bytes, 'files': {name: content}}}`. An edited one also
        # has a `root_uuid` and the `old_uuids`
        self.submissions = {}
        # `{root uuid: supplement}`
        self.supplements = defaultdict(dict)
        # `{uid: content}`, oldest first
        self.versions = {}

    @property
    def transport(self):
        return httpx.MockTransport(self._handle)

    def deploy(self, content):
        """
        Deploy a version that does not come from the application.
        """

        uid = f'd{len(self.versions) + 1}'
        settings = content.get('settings') or {}
        self.versions[uid] = content
        self.asset |= {
            'content': content,
            'deployed_version_id': uid,
            'deployment__encrypted': {'public_key', 'submission_url'}
            <= settings.keys(),
            'has_deployment': True,
            'version_id': uid,
        }

    def _handle(self, request):
        if request.headers['Authorization'] != 'Token secret':
            return httpx.Response(401, json={'detail': 'Invalid token.'})
        path = request.url.path.removeprefix(f'/api/v2/assets/{COPY_UID}')
        if path == '/me/':
            return httpx.Response(200, json={'username': 'ada'})
        if path == '/submission':
            return self._receive(request)
        if path == '/api/v2/assets/' and request.method == 'GET':
            return httpx.Response(200, json={'next': None, 'results': [self.asset]})
        if path == '/api/v2/assets/':
            self.asset |= json.loads(request.content)
            return httpx.Response(201, json=self.asset)
        self.asset['deployment__submission_count'] = len(self.submissions)
        if path == '/':
            if request.method == 'PATCH':
                self.asset |= json.loads(request.content)
                self.asset['version_id'] = 'draft'
            return httpx.Response(200, json=self.asset)
        if path == '/deployment/' and self.deployment_failures:
            return self.deployment_failures.pop(0)
        if path == '/files/' and self.file_failures:
            return self.file_failures.pop(0)
        if path == '/deployment/':
            assert (request.method == 'PATCH') == self.asset['has_deployment']
            self.deploy(self.asset['content'])
            return httpx.Response(200, json={})
        if path == '/data/' and not self.is_data_visible:
            return httpx.Response(404, json={'detail': 'Not found.'})
        if path == '/data/validation_statuses/':
            return self._change_statuses(request)
        if path == '/data/' and '_id' in request.url.params['query']:
            return self._list_submissions(request.url.params)
        if path == '/data/':
            # See `get_attachment_names()`
            query = json.loads(request.url.params['query'])
            assert 'meta/rootUuid' not in json.loads(request.url.params['fields'])
            submission = next(
                (
                    submission
                    for instance_id, submission in self.submissions.items()
                    if self._get_root_uuid(instance_id) == query['meta/rootUuid']
                ),
                None,
            )
            attachments = [
                {'media_file_basename': name, 'is_deleted': False}
                for name in (submission or {'files': ()})['files']
            ]
            results = [{'_attachments': attachments}] if submission else []
            return httpx.Response(
                200, json={'count': len(results), 'next': None, 'results': results}
            )
        if path == '/files/':
            parts = _read_multipart(request)
            files = {b'form_media': self.form_media, b'map_layer': self.map_layers}[
                parts['file_type'][1]
            ]
            files[parts['content'][0]] = parts['content'][1]
            self.file_descriptions.append(parts['description'][1].decode())
            self.asset.setdefault('files', []).append(
                {
                    'file_type': parts['file_type'][1].decode(),
                    'metadata': json.loads(parts['metadata'][1]),
                }
            )
            return httpx.Response(201, json={})
        if path == '/versions/':
            results = [{'uid': uid} for uid in reversed(self.versions)]
            return httpx.Response(200, json={'next': None, 'results': results})
        if (
            path.startswith('/advanced-features/')
            and self.advanced_features is not None
        ):
            return self._handle_features(request, path.split('/')[2])
        if match := re.fullmatch(r'/data/([\w-]+)/supplement/', path):
            if f'uuid:{match[1]}' not in map(
                self._get_root_uuid, list(self.submissions)
            ):
                return httpx.Response(404, json={'detail': 'Not found.'})
            supplement = self.supplements[match[1]]
            if request.method == 'PATCH' and (
                error := self._revise(supplement, json.loads(request.content))
            ):
                return httpx.Response(400, json={'detail': error})
            return httpx.Response(200, json=supplement)
        if match := re.fullmatch(r'/versions/(\w+)/', path):
            content = self.versions[match[1]]
            return httpx.Response(200, json={'uid': match[1], 'content': content})
        return httpx.Response(404, json={'detail': 'Not found.'})

    def _change_statuses(self, request):
        """
        See `set_instance_validation_statuses()` of KPI.
        """

        payload = json.loads(request.content)['payload']
        ids, status = payload['submission_ids'], payload['validation_status.uid']
        assert bool(status) == (request.method == 'PATCH')
        instance_ids = dict(enumerate(self.submissions, start=101))
        if not ids or set(ids) - instance_ids.keys():
            return httpx.Response(
                400, json={'detail': 'One or more submission ids are invalid'}
            )
        self.status_changes.append((request.method, status, len(ids)))
        for submission_id in ids:
            self.statuses[instance_ids[submission_id]] = status
        return httpx.Response(200, json={'detail': 'updated'})

    def _edit(self, xml, root, replaced_id):
        """
        Replace a submission, see `_get_instance()` of KPI.
        """

        if replaced_id not in self.submissions:
            is_old = any(
                replaced_id in submission.get('old_uuids', ())
                for submission in self.submissions.values()
            )
            return _answer(410 if is_old else 404, 'Invalid submission')
        instance_id = root.findtext('{*}meta/{*}instanceID')
        submission = self.submissions[replaced_id]
        assert root.findtext('{*}meta/{*}rootUuid') == self._get_root_uuid(replaced_id)
        submission['root_uuid'] = self._get_root_uuid(replaced_id)
        submission.setdefault('old_uuids', []).append(replaced_id)
        submission['xml'] = xml
        # The ids depend on the order
        self.submissions = {
            instance_id if key == replaced_id else key: value
            for key, value in self.submissions.items()
        }
        if replaced_id in self.statuses:
            self.statuses[instance_id] = self.statuses.pop(replaced_id)
        return None

    def _get_root_uuid(self, instance_id):
        return self.submissions[instance_id].get('root_uuid', instance_id)

    def _handle_features(self, request, uid):
        """
        See `QuestionAdvancedFeatureViewSet` of KPI.
        """

        if request.method == 'GET':
            return httpx.Response(200, json=list(self.advanced_features.values()))
        data = json.loads(request.content)
        if request.method == 'POST':
            names = [
                (f['question_xpath'], f['action'])
                for f in self.advanced_features.values()
            ]
            assert (data['question_xpath'], data['action']) not in names
            uid = f'f{len(self.advanced_features) + 1}'
            self.advanced_features[uid] = {**data, 'uid': uid}
            return httpx.Response(201, json=self.advanced_features[uid])
        feature = self.advanced_features[uid]
        if feature['action'] == 'manual_qual':
            uuids = {question['uuid'] for question in data['params']}
            for question in feature['params']:
                if question['uuid'] not in uuids:
                    data['params'].append({**question, 'options': {'deleted': True}})
            feature['params'] = data['params']
        else:
            feature['params'] += [
                params for params in data['params'] if params not in feature['params']
            ]
        return httpx.Response(200, json=feature)

    def _list_submissions(self, params):
        query = json.loads(params['query'])
        self.queries.append(query)
        last_id = query['_id']['$gt']
        root_uuids = query.get('meta/rootUuid', {}).get('$in')
        results = []
        for submission_id, instance_id in enumerate(self.submissions, start=101):
            status = self.statuses.get(instance_id)
            results.append(
                {
                    '_id': submission_id,
                    '_uuid': instance_id.removeprefix('uuid:'),
                    'meta/rootUuid': self._get_root_uuid(instance_id),
                    '_validation_status': {'uid': status} if status else {},
                }
            )
        results = [
            result
            for result in results
            if result['_id'] > last_id
            and (root_uuids is None or result['meta/rootUuid'] in root_uuids)
        ]
        return httpx.Response(200, json={'count': len(results), 'results': results})

    def _revise(self, supplement, data):
        """
        See `SubmissionSupplement.revise_data()` of KPI. Return what is wrong, if
        anything.
        """

        assert data.pop('_version') == '20250820'
        ((path, actions),) = data.items()
        ((action, value),) = actions.items()
        params = next(
            (
                feature['params']
                for feature in self.advanced_features.values()
                if (feature['question_xpath'], feature['action']) == (path, action)
            ),
            None,
        )
        if params is None:
            return 'This question does not exist or is not configured'
        key = 'uuid' if action == 'manual_qual' else 'language'
        if value[key] not in [item[key] for item in params]:
            return 'Invalid payload'

        groups = supplement.setdefault(path, {})
        if action == 'manual_translation':
            types = get_question_types(self.asset['content'])
            if types[path] == 'text':
                if 'source_language' not in value:
                    return 'Source language not found'
            elif 'source_language' in value:
                return '`source_language` is only accepted for text questions'
            elif 'manual_transcription' not in groups:
                return 'No transcription found'
        group = groups.setdefault(action, {})
        if action != 'manual_transcription':
            group = group.setdefault(value[key], {})
        versions = group.setdefault('_versions', [])
        if 'verified' in value:
            assert 'value' not in value
            versions[0]['verified'] = value['verified']
            return None
        self.dates_count += 1
        # Later than everything in the original project
        date = f'2027-01-01T00:00:00.{self.dates_count:06}Z'
        versions.insert(0, {'_data': value, '_dateCreated': date})
        if action != 'manual_qual':
            versions[0]['_dateAccepted'] = date
        return None

    def _receive(self, request):
        if request.method == 'HEAD':
            headers = {'X-OpenRosa-Accept-Content-Length': str(MAX_CONTENT_LENGTH)}
            return httpx.Response(204, headers=headers)

        self.posts_count += 1
        if self.failures:
            return self.failures.pop(0)
        parts = _read_multipart(request)
        _, xml = parts.pop('xml_submission_file')
        files = {name: content for name, (_, content) in parts.items()}
        self.posted_files.append(sorted(files))
        root = etree.fromstring(xml)
        assert root.get('id') == COPY_UID
        instance_id = root.findtext('{*}meta/{*}instanceID')

        submission = self.submissions.get(instance_id)
        replaced_id = root.findtext('{*}meta/{*}deprecatedID')
        is_edit = replaced_id and not (submission and submission['xml'] == xml)
        if is_edit:
            if error := self._edit(xml, root, replaced_id):
                return error
            submission = self.submissions[instance_id]
            is_new = True
        elif submission is None:
            submission = {'xml': xml, 'files': {}}
            self.submissions[instance_id] = submission
            is_new = True
        elif submission['xml'] != xml:
            return _answer(409, 'Submission with this instance ID already exists')
        else:
            is_new = bool(files.keys() - submission['files'].keys())
        submission['files'] |= files
        self._delete_unknown_files(root, submission['files'])
        return _answer(201, 'Thanks') if is_new else _answer(202, 'Duplicate')

    def _delete_unknown_files(self, root, files):
        media_paths = get_media_paths(self.versions[self.asset['deployed_version_id']])
        if not media_paths:
            return
        media_paths |= get_media_paths(
            self.versions.get(root.findtext('__version__'), {})
        )
        known_names = {root.findtext(path) for path in media_paths}
        for name in files.keys() - known_names:
            if not name.endswith('.enc'):
                del files[name]


def _answer(status_code, message):
    return httpx.Response(
        status_code,
        text='<OpenRosaResponse xmlns="http://openrosa.org/http/response">'
        f'<message>{message}</message></OpenRosaResponse>',
    )


def _read_multipart(request):
    """
    Return `{field name: (file name, content)}`.
    """

    boundary = re.search('boundary=(.+)', request.headers['Content-Type'])[1]
    parts = {}
    for part in request.read().split(f'--{boundary}'.encode())[1:-1]:
        headers, content = part.split(b'\r\n\r\n', 1)
        name = re.search(rb' name="([^"]*)"', headers)[1].decode()
        filename = re.search(rb'filename="([^"]*)"', headers)
        parts[name] = (filename and filename[1].decode(), content.removesuffix(b'\r\n'))
    return parts
