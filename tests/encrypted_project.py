import base64
import json
from pathlib import Path

from kobo_courier.crypto import get_public_key_text, load_private_key

FIXTURES = Path(__file__).parent / 'fixtures'
KEY_PATH = FIXTURES / 'briefcase/encrypted-form-key.pem'
ENKETO_SUBMISSIONS = json.loads(
    (FIXTURES / 'enketo/submissions.json').read_text(encoding='utf-8')
)


def add_encrypted_submissions(server):
    private_key = load_private_key(KEY_PATH.read_bytes())
    server.versions['v2'] = {
        'survey': [],
        'settings': {'public_key': get_public_key_text(private_key.public_key())},
    }
    server.asset.update(deployment__encrypted=True, deployed_version_id='v2')
    for submission_id, submission in enumerate(ENKETO_SUBMISSIONS, start=1):
        # All the fixtures share the same `instanceID`
        server.add_submission(
            submission_id,
            '5f0c9d1e-3b1c-4a52-9c11-0f6a4b7d2e10',
            submission['envelope'],
            {
                filename: base64.b64decode(content)
                for filename, content in submission['encryptedFiles'].items()
            },
            **{'meta/rootUuid': f'uuid:root-{submission_id}'},
        )
