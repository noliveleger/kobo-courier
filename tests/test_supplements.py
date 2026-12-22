"""
The transcripts, the translations and the analysis of the submissions.
"""

import json

import pytest

from kobo_courier.api.kpi import KpiClient
from kobo_courier.api.openrosa import OpenRosaClient
from kobo_courier.crypto import generate_key_pair
from kobo_courier.keys import KeyStore
from kobo_courier.services.destination import Destination
from kobo_courier.services.pull import pull_project
from kobo_courier.services.push import PushOptions, create_copy, push_project
from kobo_courier.services.supplements import (
    get_nothing_to_send_reason,
    get_pending_supplements,
)
from kobo_courier.storage import ProjectStore
from kobo_courier.supplement import Kind, count_pending_values, get_values
from tests.fake_destination import COPY_UID, FakeDestination
from tests.fake_server import ASSET_UID, FakeKpi

OPENROSA_URL = 'https://kc.other.example.org'
CHOICE, OTHER_CHOICE = {'uuid': 'c1', 'labels': {}}, {'uuid': 'c2', 'labels': {}}
NOTE = {'uuid': 'q3', 'type': 'qualNote', 'labels': {'_default': 'Be fair'}}
SELECT = {
    'uuid': 'q2',
    'type': 'qualSelectMultiple',
    'labels': {'_default': 'Topics'},
    'choices': [CHOICE, OTHER_CHOICE],
}
TEXT = {'uuid': 'q1', 'type': 'qualText', 'labels': {'_default': 'Mood'}}


@pytest.fixture
def destination_server():
    return FakeDestination()


@pytest.fixture
def key_store(tmp_path):
    return KeyStore(tmp_path / 'config')


@pytest.fixture
def server():
    """
    A project with one submission, that has some of everything.
    """

    server = FakeKpi()
    server.versions = {'v1': _form()}
    server.advanced_features = [
        _feature('audio', 'automatic_google_transcription', _languages('fr', 'en')),
        _feature('audio', 'manual_transcription', _languages('en')),
        _feature('audio', 'automatic_google_translation', _languages('es')),
        _feature('audio', 'manual_qual', [TEXT, SELECT, NOTE]),
        _feature('audio', 'automatic_bedrock_qual', [{'uuid': 'q1'}]),
        _feature('name', 'manual_translation', _languages('en')),
    ]
    server.add_submission(1, 'uuid-1', _xml('uuid-1'))
    server.supplements['uuid-1'] = {
        '_version': '20250820',
        'audio': {
            'automatic_google_transcription': _versions(
                _automatic(
                    2, 'Bonjour', is_accepted=True, language='fr', locale='fr-CA'
                ),
                {
                    '_data': {'status': 'failed', 'language': 'fr'},
                    '_dateCreated': _date(1),
                },
            ),
            'automatic_google_translation': {
                'es': _versions(_automatic(3, 'Hola', is_accepted=True, language='es'))
            },
            'automatic_bedrock_qual': {
                'q1': _versions({**_automatic(4, 'Happy', uuid='q1'), 'verified': True})
            },
            'manual_qual': {'q2': _versions(_manual(4, ['c1'], uuid='q2'))},
        },
        'name': {
            'manual_translation': {
                'en': _versions(_manual(5, 'Zoe', language='en', source_language='el'))
            }
        },
    }
    return server


@pytest.fixture
def store(tmp_path):
    return ProjectStore(tmp_path / 'storage', FakeKpi.url, ASSET_UID)


def test_automatic_becomes_manual(server, store, key_store, destination_server):
    assert _pull(server, store, key_store).supplements == 1
    report = _send_to_copy(store, key_store, destination_server)
    assert report.is_complete, str(report)
    supplements = report.supplements
    assert (supplements.submissions, supplements.automatic) == (1, 3)
    assert supplements.sent == {
        Kind.TRANSCRIPT: 1,
        Kind.TRANSLATION: 2,
        Kind.ANALYSIS: 2,
    }

    features = {
        (feature['question_xpath'], feature['action']): feature['params']
        for feature in destination_server.advanced_features.values()
    }
    assert features == {
        ('audio', 'manual_transcription'): _languages('fr', 'en'),
        ('audio', 'manual_translation'): _languages('es'),
        ('audio', 'manual_qual'): [TEXT, SELECT, NOTE],
        ('name', 'manual_translation'): _languages('en'),
    }

    values = get_values(destination_server.supplements['uuid-1'])
    assert [(v.id, v.data, v.is_verified) for v in values] == [
        (
            ('audio', Kind.TRANSCRIPT, ''),
            {'language': 'fr', 'locale': 'fr-CA', 'value': 'Bonjour'},
            False,
        ),
        (
            ('audio', Kind.TRANSLATION, 'es'),
            {'language': 'es', 'value': 'Hola'},
            False,
        ),
        (
            ('name', Kind.TRANSLATION, 'en'),
            {'language': 'en', 'source_language': 'el', 'value': 'Zoe'},
            False,
        ),
        (('audio', Kind.ANALYSIS, 'q1'), {'uuid': 'q1', 'value': 'Happy'}, True),
        (('audio', Kind.ANALYSIS, 'q2'), {'uuid': 'q2', 'value': ['c1']}, False),
    ]


def test_changes_are_sent_again(server, store, key_store, destination_server):
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    count = destination_server.dates_count
    assert _pull(server, store, key_store).supplements == 0
    assert _send(store, key_store, destination_server).supplements.submissions == 0

    # The submission itself does not change
    versions = server.supplements['uuid-1']['audio']['automatic_google_transcription']
    versions['_versions'].insert(0, _manual(6, 'Bonsoir', language='fr'))
    report = _pull(server, store, key_store)
    assert (report.created, report.updated, report.supplements) == (0, 0, 1)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.supplements.sent) == (0, {Kind.TRANSCRIPT: 1})
    assert 'Added to 1 submissions: 1 transcripts\n' in str(report)
    assert destination_server.dates_count == count + 1
    assert _get_texts(destination_server)['audio', Kind.TRANSCRIPT, ''] == 'Bonsoir'


def test_changes_of_the_destination_are_kept(
    server, store, key_store, destination_server
):
    _pull(server, store, key_store)
    _send_to_copy(store, key_store, destination_server)
    supplement = destination_server.supplements['uuid-1']
    transcripts = supplement['audio']['manual_transcription']['_versions']
    transcripts.insert(0, _manual(1, 'Corrected', year=2028, language='fr'))
    responses = supplement['audio']['manual_qual']['q2']['_versions']
    responses.insert(0, _manual(1, [], year=2028, uuid='q2'))

    audio = server.supplements['uuid-1']['audio']
    audio['automatic_google_transcription']['_versions'].insert(
        0, _automatic(6, 'Bonsoir', is_accepted=True, language='fr')
    )
    audio['automatic_google_translation']['es']['_versions'].insert(
        0, _automatic(7, 'Buenas noches', is_accepted=True, language='es')
    )
    audio['automatic_bedrock_qual']['q1']['_versions'].insert(
        0, _automatic(8, 'Tired', uuid='q1')
    )
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert report.supplements.kept == {
        'uuid-1': [
            'fr transcript of audio',
            # It is the translation of another transcript
            'es translation of audio',
            "analysis of audio, 'Topics'",
        ]
    }
    assert 'which keeps its own:\n- uuid-1\n    fr transcript of audio' in str(report)
    texts = _get_texts(destination_server)
    assert texts['audio', Kind.TRANSCRIPT, ''] == 'Corrected'
    assert texts['audio', Kind.TRANSLATION, 'es'] == 'Hola'
    assert texts['audio', Kind.ANALYSIS, 'q1'] == 'Tired'
    assert ('audio', Kind.ANALYSIS, 'q2') not in texts
    # It is said once
    assert _send(store, key_store, destination_server).supplements.kept == {}


def test_disabled(server, store, key_store, destination_server):
    destination_server.deploy(_form())
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server, is_enabled=False)
    assert (report.sent, report.is_complete) == (1, True)
    assert 'of 1 submissions were not uploaded: the option was off' in str(report)
    assert destination_server.advanced_features == {}
    assert destination_server.supplements == {}

    report = _send(store, key_store, destination_server)
    assert (report.sent, report.supplements.submissions) == (0, 1)


def test_encrypted_project_gets_nothing(server, store, key_store, destination_server):
    _pull(server, store, key_store)
    _, public_key = generate_key_pair()
    form = _form()
    form['settings'] = {
        'public_key': public_key.decode(),
        'submission_url': f'{OPENROSA_URL}/submission',
    }
    destination_server.deploy(form)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, True)
    assert 'of 1 submissions were not uploaded: the project is encrypted' in str(report)
    assert destination_server.advanced_features == {}
    assert destination_server.supplements == {}

    # There is no reason to update a project that was downloaded long ago
    path = store.directory / 'project/project.json'
    project = json.loads(path.read_text(encoding='utf-8'))
    del project['courier_advanced_features']
    path.write_text(json.dumps(project), encoding='utf-8')
    with store._connect() as connection:
        connection.execute('DELETE FROM supplements')
    report = _send(store, key_store, destination_server)
    assert 'update the project' not in str(report)


def test_nothing_to_send(server, store, key_store, destination_server):
    supplement = server.supplements.pop('uuid-1')
    _pull(server, store, key_store)
    assert get_nothing_to_send_reason(store) == 'this project has none'

    # As an older version of the application left it
    path = store.directory / 'project/project.json'
    project = json.loads(path.read_text(encoding='utf-8'))
    del project['courier_advanced_features']
    path.write_text(json.dumps(project), encoding='utf-8')
    server.supplements['uuid-1'] = supplement
    assert 'update the project first' in get_nothing_to_send_reason(store)
    destination_server.deploy(_form())
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, True)
    assert 'analysis were not uploaded: update the project first' in str(report)

    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.supplements.submissions) == (0, 1)
    assert 'already has them' in get_nothing_to_send_reason(store)


def test_other_project_keeps_its_questions(
    server, store, key_store, destination_server
):
    their_question = {'uuid': 'q9', 'type': 'qualText', 'labels': {'_default': 'Why?'}}
    destination_server.advanced_features = {
        'f1': {
            **_feature(
                'audio',
                'manual_qual',
                [their_question, {**SELECT, 'choices': [CHOICE]}],
            ),
            'uid': 'f1',
        }
    }
    destination_server.deploy(_form())
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert report.is_complete, str(report)
    features = {
        (feature['question_xpath'], feature['action']): feature['params']
        for feature in destination_server.advanced_features.values()
    }
    # The note has no response, so the other project does not need it
    assert features['audio', 'manual_qual'] == [their_question, SELECT, TEXT]
    assert features['audio', 'manual_transcription'] == _languages('fr')


@pytest.mark.parametrize(
    'is_old, refusal', [(True, 'is too old'), (False, 'not allowed to edit')]
)
def test_refusals(server, store, key_store, destination_server, is_old, refusal):
    destination_server.deploy(_form())
    if is_old:
        destination_server.advanced_features = None
    else:
        destination_server.asset['owner__username'] = 'bob'
        destination_server.asset['effective_permissions'] = [
            {'codename': 'add_submissions'},
            {'codename': 'view_submissions'},
        ]
    _pull(server, store, key_store)
    report = _send(store, key_store, destination_server)
    assert (report.sent, report.is_complete) == (1, False)
    assert refusal in str(report)
    key = f'{FakeDestination.url}/{COPY_UID}'
    assert [entry.id for entry in get_pending_supplements(store, key)] == [1]


def test_refused_value_is_reported(server, store, key_store, destination_server):
    # Nothing says which language it was translated from
    translations = server.supplements['uuid-1']['name']['manual_translation']['en']
    del translations['_versions'][0]['_data']['source_language']
    _pull(server, store, key_store)
    report = _send_to_copy(store, key_store, destination_server)
    assert (report.is_complete, report.supplements.submissions) == (False, 1)
    ((name, (reason,)),) = report.supplements.failed.items()
    assert name == 'uuid-1'
    assert reason.startswith('en translation of name: ')
    assert 'Source language not found' in reason
    assert [(e.root_uuid, str(e)) for e in report.errors] == [('uuid-1', reason)]
    assert not any(reason in message for message in report.count_warnings())

    # What is already there is not sent again
    count = destination_server.dates_count
    assert _send(store, key_store, destination_server).supplements.submissions == 0
    assert destination_server.dates_count == count


@pytest.mark.parametrize(
    'manual, automatic, expected_value, unreviewed_count',
    [
        # The last one that was accepted wins
        ([(1, 'old')], [(2, 'new', True)], 'new', 0),
        ([(3, 'new')], [(2, 'old', True)], 'new', 0),
        # Nobody accepted the automatic one
        ([], [(2, 'new', False)], None, 1),
        ([(1, 'old')], [(2, 'new', False)], 'old', 1),
        ([(3, 'new')], [(2, 'old', False)], 'new', 0),
        # Deleted
        ([(3, None), (1, 'old')], [(2, 'older', True)], None, 0),
        ([(3, 'new'), (2, None)], [(1, 'old', True)], 'new', 0),
    ],
)
def test_selected_transcript(manual, automatic, expected_value, unreviewed_count):
    supplement = {
        'audio': {
            'manual_transcription': _versions(
                *(_manual(day, value, language='fr') for day, value in manual)
            ),
            'automatic_google_transcription': _versions(
                *(
                    _automatic(day, value, is_accepted, language='fr')
                    for day, value, is_accepted in automatic
                )
            ),
        }
    }
    values = [value.data['value'] for value in get_values(supplement)]
    assert values == ([expected_value] if expected_value else [])
    assert count_pending_values(supplement) == unreviewed_count


def test_unreviewed_is_left_out(server, store, key_store, destination_server):
    server.supplements['uuid-1'] = {
        '_version': '20250820',
        'audio': {
            'automatic_google_transcription': _versions(
                _automatic(2, 'Bonjour', language='fr')
            )
        },
    }
    _pull(server, store, key_store)
    assert 'nobody accepted them' in get_nothing_to_send_reason(store)
    report = _send_to_copy(store, key_store, destination_server)
    assert report.supplements.unreviewed == 1
    assert 'nobody accepted them' in str(report)
    assert destination_server.supplements == {}


def _automatic(day, value, is_accepted=False, **data):
    version = {
        '_data': {'status': 'complete', 'value': value, **data},
        '_dateCreated': _date(day),
    }
    return version | ({'_dateAccepted': _date(day)} if is_accepted else {})


def _date(day, year=2026):
    return f'{year}-12-{day:02}T10:00:00.000000Z'


def _feature(question_xpath, action, params):
    return {'question_xpath': question_xpath, 'action': action, 'params': params}


def _form():
    return {
        'survey': [
            {'type': 'text', 'name': 'name', '$autoname': 'name'},
            {'type': 'audio', 'name': 'audio', '$autoname': 'audio'},
        ],
        'settings': {},
    }


def _get_texts(destination_server):
    values = get_values(destination_server.supplements['uuid-1'])
    return {value.id: value.data['value'] for value in values}


def _languages(*codes):
    return [{'language': code} for code in codes]


def _manual(day, value, year=2026, **data):
    version = {'_data': {'value': value, **data}, '_dateCreated': _date(day, year)}
    is_response = 'uuid' in data
    return version | ({} if is_response else {'_dateAccepted': _date(day, year)})


def _never_called(key):
    raise AssertionError(f'The passphrase of {key.name} must not be asked for')


def _pull(server, store, key_store):
    with KpiClient(server.url, 'secret', server.transport) as client:
        return pull_project(client, store, key_store)


def _send(store, key_store, destination_server, is_enabled=True):
    url, transport = destination_server.url, destination_server.transport
    with (
        KpiClient(url, 'secret', transport) as kpi,
        OpenRosaClient(OPENROSA_URL, 'secret', transport) as openrosa,
    ):
        return push_project(
            store,
            Destination(kpi, openrosa, COPY_UID),
            key_store,
            _never_called,
            PushOptions(can_send_supplements=is_enabled),
            OPENROSA_URL,
        )


def _send_to_copy(store, key_store, destination_server):
    url, transport = destination_server.url, destination_server.transport
    with KpiClient(url, 'secret', transport) as client:
        assert create_copy(store, client) == COPY_UID
    return _send(store, key_store, destination_server)


def _versions(*versions):
    return {'_versions': list(versions)}


def _xml(uuid):
    return (
        f'<{ASSET_UID} id="{ASSET_UID}" version="1"><name>Ζωή</name>'
        '<audio>a.m4a</audio><__version__>v1</__version__>'
        f'<meta><instanceID>uuid:{uuid}</instanceID></meta></{ASSET_UID}>'
    )
