import base64
import hashlib
import json
from pathlib import Path

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from kobo_courier.constants import SCRYPT_OID
from kobo_courier.crypto import (
    Envelope,
    IvScheme,
    SignatureStatus,
    decrypt_submission,
    generate_key_pair,
    get_public_key_text,
    is_encrypted,
    load_private_key,
    load_public_key,
    normalize_public_key,
)
from kobo_courier.exceptions import DecryptionError, PassphraseError, WrongKeyError

FIXTURES = Path(__file__).parent / 'fixtures'
BRIEFCASE = FIXTURES / 'briefcase'
ENKETO_SUBMISSIONS = {
    submission['name']: submission
    for submission in json.loads(
        (FIXTURES / 'enketo/submissions.json').read_text(encoding='utf-8')
    )
}


def test_decrypt_briefcase_submission_with_media(tmp_path):
    """
    The digests are those of the plain photos of the Briefcase repository.
    """

    result = _decrypt_briefcase('encrypted-form-media', tmp_path)

    assert result.signature_status == SignatureStatus.VALID
    assert result.iv_scheme == IvScheme.STANDARD
    assert result.media_filenames == ['1538040007350.jpg', '1538040019351.jpg']
    assert _sha256(tmp_path / '1538040007350.jpg') == (
        '9c3041290f1d997fc2e3fd1462919bcb406d3fa2719f8f10089a0da614cc44ac'
    )
    assert _sha256(tmp_path / '1538040019351.jpg') == (
        '5579cf514ca5fc34e037509c1f573eb30c1291235ad43a0c3427a58ec4ecf4eb'
    )
    assert b'<name>My name</name>' in (tmp_path / 'submission.xml').read_bytes()


def test_decrypt_briefcase_submission_without_media(tmp_path):
    result = _decrypt_briefcase('encrypted-form', tmp_path)

    assert result.signature_status == SignatureStatus.VALID
    assert result.media_filenames == []


@pytest.mark.parametrize(
    'name,iv_scheme',
    [
        ('current', IvScheme.STANDARD),
        ('overflow in the second photo', IvScheme.ENKETO_OVERFLOW),
        ('overflow in the data', IvScheme.ENKETO_OVERFLOW),
        ('signature without UTF-8', IvScheme.STANDARD),
        ('overflow and signature without UTF-8', IvScheme.ENKETO_OVERFLOW),
    ],
)
def test_decrypt_enketo_submission(name, iv_scheme, tmp_path):
    submission = ENKETO_SUBMISSIONS[name]
    result = _decrypt_enketo(submission, tmp_path)

    assert result.signature_status == SignatureStatus.VALID
    assert result.iv_scheme == iv_scheme
    assert (tmp_path / 'out/submission.xml').read_text(encoding='utf-8') == submission[
        'xml'
    ]
    for filename, content in submission['files'].items():
        assert (tmp_path / 'out' / filename).read_bytes() == base64.b64decode(content)


def test_decrypt_keeps_readable_data_when_signature_does_not_match(tmp_path):
    submission = ENKETO_SUBMISSIONS['overflow in the data']
    envelope = submission['envelope'].replace('id="aFormUid"', 'id="anotherForm"')
    result = _decrypt_enketo({**submission, 'envelope': envelope}, tmp_path)

    assert result.signature_status == SignatureStatus.MISMATCH
    assert result.iv_scheme == IvScheme.ENKETO_OVERFLOW
    assert (tmp_path / 'out/submission.xml').read_text(encoding='utf-8') == submission[
        'xml'
    ]


def test_decrypt_with_another_key(tmp_path):
    envelope = Envelope.from_xml(
        (BRIEFCASE / 'encrypted-form-submission.xml').read_bytes()
    )
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    with pytest.raises(WrongKeyError):
        decrypt_submission(envelope, private_key, tmp_path.joinpath, tmp_path)


def test_generate_key_pair():
    private_pem, public_pem = generate_key_pair()

    private_key = load_private_key(private_pem)
    assert private_key.key_size == 3072
    assert get_public_key_text(private_key.public_key()) == normalize_public_key(
        public_pem.decode()
    )


def test_generate_key_pair_with_passphrase():
    """
    The passphrase goes through scrypt, with N = 2^14, r = 8 and p = 5, which
    OpenSSL can read too. Both `cryptography` and OpenSSL check the encoding.
    """

    private_pem, _ = generate_key_pair('pässwörd')

    assert private_pem.startswith(b'-----BEGIN ENCRYPTED PRIVATE KEY-----\n')
    lines = private_pem.decode().strip().splitlines()
    assert all(len(line) <= 64 for line in lines)
    der = base64.b64decode(''.join(lines[1:-1]))
    assert SCRYPT_OID in der
    # The salt, then N, r and p
    assert bytes.fromhex('02024000' '020108' '020105') in der
    assert load_private_key(private_pem, 'pässwörd').key_size == 3072
    with pytest.raises(PassphraseError):
        load_private_key(private_pem)
    with pytest.raises(PassphraseError):
        load_private_key(private_pem, 'passwörd')


@pytest.mark.parametrize('key_size, is_accepted', [(1024, False), (2048, True)])
def test_load_public_key_size(key_size, is_accepted):
    """
    Most forms have a key of 2048 bits, which the instructions of KoboToolbox give.
    """

    private_key = rsa.generate_private_key(public_exponent=65537, key_size=key_size)
    text = get_public_key_text(private_key.public_key())

    if is_accepted:
        assert load_public_key(text).key_size == key_size
    else:
        with pytest.raises(DecryptionError):
            load_public_key(text)


def test_envelope_must_be_complete():
    with pytest.raises(DecryptionError):
        Envelope.from_xml(b'<data id="form" encrypted="yes"/>')


def test_is_encrypted():
    assert is_encrypted((BRIEFCASE / 'encrypted-form-submission.xml').read_bytes())
    assert not is_encrypted(b'<data id="form"><name>Ada</name></data>')


def test_load_private_key_with_passphrase():
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = private_key.private_bytes(
        serialization.Encoding.PEM,
        serialization.PrivateFormat.PKCS8,
        serialization.BestAvailableEncryption(b'secret'),
    )

    loaded_key = load_private_key(pem, 'secret')
    assert loaded_key.private_numbers() == private_key.private_numbers()
    with pytest.raises(PassphraseError):
        load_private_key(pem)
    with pytest.raises(PassphraseError):
        load_private_key(pem, 'wrong')


def test_public_key_matches_form_setting():
    """
    The form of the Briefcase fixture holds the public key that its private key
    must give.
    """

    private_key = load_private_key(
        (BRIEFCASE / 'encrypted-form-media-key.pem').read_bytes()
    )
    public_key = get_public_key_text(private_key.public_key())

    assert public_key.startswith('MIIBIjANBgkqhkiG9w0BAQEFAAOCAQ8AMIIBCgKCAQEA8RDcKKUN')
    pasted_key = f'-----BEGIN PUBLIC KEY-----\n{public_key[:64]}\n{public_key[64:]}\n'
    assert normalize_public_key(pasted_key) == public_key


def _decrypt_briefcase(form_name, destination):
    envelope = Envelope.from_xml(
        (BRIEFCASE / f'{form_name}-submission.xml').read_bytes()
    )
    private_key = load_private_key((BRIEFCASE / f'{form_name}-key.pem').read_bytes())
    return decrypt_submission(
        envelope,
        private_key,
        lambda filename: BRIEFCASE / f'{form_name}-{filename}',
        destination,
    )


def _decrypt_enketo(submission, tmp_path):
    for filename, content in submission['encryptedFiles'].items():
        (tmp_path / filename).write_bytes(base64.b64decode(content))
    destination = tmp_path / 'out'
    destination.mkdir()
    private_key = load_private_key((BRIEFCASE / 'encrypted-form-key.pem').read_bytes())
    return decrypt_submission(
        Envelope.from_xml(submission['envelope'].encode()),
        private_key,
        tmp_path.joinpath,
        destination,
    )


def _sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()
