"""
Encryption of ODK submissions, see
https://getodk.github.io/xforms-spec/encryption

A submission is encrypted with a random AES key, itself encrypted with the RSA
public key of the form. What the server receives is an envelope, an XML document
that names the encrypted files. The data is in the last one,
`submission.xml.enc`.
"""

import base64
import hashlib
import io
import os
import re
from collections.abc import Callable, Iterator
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path

from cryptography.hazmat.decrepit.ciphers.modes import CFB
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import padding as rsa_padding
from cryptography.hazmat.primitives.asymmetric.rsa import (
    RSAPrivateKey,
    RSAPublicKey,
    generate_private_key,
)
from cryptography.hazmat.primitives.ciphers import Cipher
from cryptography.hazmat.primitives.ciphers.algorithms import AES
from cryptography.hazmat.primitives.ciphers.modes import CBC
from cryptography.hazmat.primitives.kdf.scrypt import Scrypt
from cryptography.hazmat.primitives.padding import PKCS7
from lxml import etree

from kobo_courier.constants import (
    AES_256_CBC_OID,
    AES_KEY_SIZE,
    CHUNK_SIZE,
    DER_INTEGER,
    DER_OCTET_STRING,
    DER_SEQUENCE,
    ENCRYPTED_SUFFIX,
    ENVELOPE_NAMESPACE,
    MIN_RSA_KEY_SIZE,
    OPENROSA_NAMESPACE,
    PBES2_OID,
    PEM_LINE_LENGTH,
    RSA_KEY_SIZE,
    SCRYPT_BLOCK_SIZE,
    SCRYPT_COST,
    SCRYPT_OID,
    SCRYPT_PARALLELIZATION,
    SCRYPT_SALT_SIZE,
    SUBMISSION_FILENAME,
)
from kobo_courier.exceptions import DecryptionError, PassphraseError, WrongKeyError
from kobo_courier.paths import sanitize_filename
from kobo_courier.xml import get_child_text, get_local_name, parse_xml

OAEP = rsa_padding.OAEP(
    mgf=rsa_padding.MGF1(algorithm=hashes.SHA256()),
    algorithm=hashes.SHA256(),
    label=None,
)


class IvScheme(Enum):
    """
    How the initialization vector of each file was derived.
    """

    # What the specification, Collect and Briefcase do
    STANDARD = 'standard'
    # Enketo, before kobotoolbox/enketo#1629 (November 2026), let a byte of the
    # vector overflow into its neighbor. Briefcase cannot decrypt these files
    ENKETO_OVERFLOW = 'enketo_overflow'


class SignatureStatus(Enum):
    VALID = 'valid'
    MISSING = 'missing'
    MISMATCH = 'mismatch'


@dataclass(frozen=True)
class DecryptedSubmission:
    directory: Path
    media_filenames: list[str]
    iv_scheme: IvScheme
    signature_status: SignatureStatus


@dataclass(frozen=True)
class Envelope:
    """
    The XML document that the server stores in place of the data.
    """

    form_id: str
    version: str | None
    encrypted_key: str
    instance_id: str
    encrypted_signature: str | None
    xml_filename: str
    media_filenames: list[str] = field(default_factory=list)

    @classmethod
    def from_xml(cls, xml: bytes) -> 'Envelope':
        root = parse_xml(xml)
        instance_id = get_child_text(root, 'meta', 'instanceID') or root.get(
            'instanceID'
        )
        encrypted_key = get_child_text(root, 'base64EncryptedKey')
        xml_filename = get_child_text(root, 'encryptedXmlFile')

        if not (instance_id and encrypted_key and xml_filename):
            raise DecryptionError('The encryption envelope is incomplete')

        return cls(
            form_id=root.get('id', ''),
            version=root.get('version') or None,
            encrypted_key=encrypted_key,
            instance_id=instance_id,
            encrypted_signature=get_child_text(root, 'base64EncryptedElementSignature'),
            xml_filename=xml_filename,
            media_filenames=[
                file_node.text.strip()
                for media_node in root
                if get_local_name(media_node) == 'media'
                for file_node in media_node
                if get_local_name(file_node) == 'file' and file_node.text
            ],
        )

    def get_decrypted_filenames(self) -> dict[str, str]:
        """
        Map the local name of each decrypted media file to its name in the data.
        """

        names = map(_remove_encrypted_suffix, self.media_filenames)
        return {sanitize_filename(name): name for name in names}


def decrypt_submission(
    envelope: Envelope,
    private_key: RSAPrivateKey,
    get_encrypted_path: Callable[[str], Path],
    destination: Path,
) -> DecryptedSubmission:
    """
    Write the decrypted files of a submission to `destination`, which must be an
    existing folder.

    `get_encrypted_path` maps a file name of the envelope to the local file. A
    signature that does not match is reported, not raised: the data may be
    intact, see `_matches_signature()`.
    """

    aes_key = _decrypt_aes_key(envelope, private_key)
    expected_digest = _decrypt_signature(envelope, private_key)
    readable_scheme = None

    for iv_scheme in _get_iv_schemes(envelope, aes_key):
        try:
            media_digests, xml_digest = _decrypt_files(
                envelope, aes_key, iv_scheme, get_encrypted_path, destination
            )
        except _PaddingError:
            continue

        xml = (destination / SUBMISSION_FILENAME).read_bytes()
        if expected_digest is not None and _matches_signature(
            envelope, media_digests, xml_digest, xml, expected_digest
        ):
            return _get_result(envelope, destination, iv_scheme, SignatureStatus.VALID)
        if readable_scheme is None and _is_xml(xml):
            readable_scheme = iv_scheme

    if readable_scheme is None:
        raise DecryptionError('The decrypted data is not readable')

    # The last scheme tried may not be the one to keep
    _decrypt_files(envelope, aes_key, readable_scheme, get_encrypted_path, destination)
    return _get_result(
        envelope,
        destination,
        readable_scheme,
        (
            SignatureStatus.MISSING
            if expected_digest is None
            else SignatureStatus.MISMATCH
        ),
    )


def encrypt_submission(
    xml: bytes,
    files: dict[str, Path],
    public_key: RSAPublicKey,
    form_id: str,
    instance_id: str,
    destination: Path,
    submission_date: str | None = None,
) -> tuple[bytes, dict[str, Path]]:
    """
    Write the encrypted files of a submission to `destination`, an empty folder,
    and return its envelope and these files, by name.

    `files` are the media files, by name. `submission_date` is when the original
    server received the submission.
    """

    aes_key = os.urandom(AES_KEY_SIZE)
    encrypted_key = _encrypt_rsa(aes_key, public_key)
    ivs = _iterate_ivs(instance_id, aes_key, IvScheme.STANDARD)

    root = etree.Element(
        f'{{{ENVELOPE_NAMESPACE}}}data',
        {'encrypted': 'yes', 'id': form_id},
        nsmap={None: ENVELOPE_NAMESPACE},
    )
    _add_text(root, 'base64EncryptedKey', encrypted_key)
    if submission_date:
        root.set('submissionDate', submission_date)
    meta = etree.SubElement(
        root, f'{{{OPENROSA_NAMESPACE}}}meta', nsmap={None: OPENROSA_NAMESPACE}
    )
    _add_text(meta, 'instanceID', instance_id)

    signed_lines = [form_id, encrypted_key, instance_id]
    encrypted_files = {}
    # The data comes last
    for index, (name, source) in enumerate(
        [*files.items(), (SUBMISSION_FILENAME, xml)]
    ):
        encrypted_name = f'{name}{ENCRYPTED_SUFFIX}'
        # The local name does not matter, unlike the one that is sent
        path = destination / f'{index}{ENCRYPTED_SUFFIX}'
        digest = _encrypt_file(source, path, aes_key, next(ivs))
        signed_lines.append(f'{name}::{digest}')
        encrypted_files[encrypted_name] = path
        if source is xml:
            _add_text(root, 'encryptedXmlFile', encrypted_name)
        else:
            media = etree.SubElement(root, f'{{{ENVELOPE_NAMESPACE}}}media')
            _add_text(media, 'file', encrypted_name)

    signature = _md5(('\n'.join(signed_lines) + '\n').encode())
    _add_text(
        root, 'base64EncryptedElementSignature', _encrypt_rsa(signature, public_key)
    )
    return etree.tostring(root, encoding='utf-8', xml_declaration=True), encrypted_files


def generate_key_pair(passphrase: str | None = None) -> tuple[bytes, bytes]:
    """
    Return a new private key and its public key, both in PEM format.
    """

    private_key = generate_private_key(public_exponent=65537, key_size=RSA_KEY_SIZE)
    if passphrase:
        private_pem = protect_private_key(private_key, passphrase)
    else:
        private_pem = private_key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
    public_pem = private_key.public_key().public_bytes(
        serialization.Encoding.PEM,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return private_pem, public_pem


def get_public_key_text(public_key: RSAPublicKey) -> str:
    """
    Return the key as the `public_key` setting of a form expects it, i.e. PEM
    without its header, its footer and its line breaks.
    """

    der = public_key.public_bytes(
        serialization.Encoding.DER,
        serialization.PublicFormat.SubjectPublicKeyInfo,
    )
    return base64.b64encode(der).decode()


def is_encrypted(xml: bytes) -> bool:
    return parse_xml(xml).get('encrypted') == 'yes'


def load_private_key(pem: bytes, passphrase: str | None = None) -> RSAPrivateKey:
    try:
        private_key = serialization.load_pem_private_key(
            pem, password=passphrase.encode() if passphrase else None
        )
    except TypeError as e:
        if passphrase:
            # A passphrase was given for a key that has none
            return load_private_key(pem)
        raise PassphraseError('This private key needs a passphrase') from e
    except ValueError as e:
        if passphrase:
            raise PassphraseError('The passphrase is wrong') from e
        raise DecryptionError('This file is not a PEM private key') from e

    if not isinstance(private_key, RSAPrivateKey):
        raise DecryptionError('Only RSA keys can decrypt submissions')
    return private_key


def load_public_key(text: str) -> RSAPublicKey:
    """
    Read a public key, with or without its PEM header.
    """

    if 'PRIVATE KEY' in text:
        raise DecryptionError('This is a private key, the public one is expected')
    try:
        public_key = serialization.load_der_public_key(
            base64.b64decode(normalize_public_key(text), validate=True)
        )
    except ValueError as e:
        raise DecryptionError('This file is not a PEM public key') from e
    if (
        not isinstance(public_key, RSAPublicKey)
        or public_key.key_size < MIN_RSA_KEY_SIZE
    ):
        raise DecryptionError(
            f'An RSA key of at least {MIN_RSA_KEY_SIZE} bits is needed'
        )
    return public_key


def normalize_public_key(text: str) -> str:
    """
    Return the `public_key` setting of a form without the header, the footer
    and the white space that it may have been pasted with.
    """

    return re.sub(r'-----[^-]+-----|\s+', '', text)


def protect_private_key(private_key: RSAPrivateKey, passphrase: str) -> bytes:
    """
    Return the private key in PEM format, encrypted with a key that scrypt derives
    from the passphrase, as `openssl pkcs8 -topk8 -scrypt` does. See RFC 7914.

    `cryptography` can only derive it with PBKDF2 and 2048 iterations, which a
    graphics card tries millions of times a second. scrypt also needs memory.
    """

    salt = os.urandom(SCRYPT_SALT_SIZE)
    iv = os.urandom(AES.block_size // 8)
    kdf = Scrypt(
        salt=salt,
        length=AES_KEY_SIZE,
        n=SCRYPT_COST,
        r=SCRYPT_BLOCK_SIZE,
        p=SCRYPT_PARALLELIZATION,
    )
    encryptor = Cipher(AES(kdf.derive(passphrase.encode())), CBC(iv)).encryptor()
    padder = PKCS7(AES.block_size).padder()
    der = private_key.private_bytes(
        serialization.Encoding.DER,
        serialization.PrivateFormat.PKCS8,
        serialization.NoEncryption(),
    )
    encrypted_der = (
        encryptor.update(padder.update(der) + padder.finalize()) + encryptor.finalize()
    )

    # EncryptedPrivateKeyInfo, with the parameters of PBES2
    algorithm = _encode_der_sequence(
        PBES2_OID,
        _encode_der_sequence(
            _encode_der_sequence(
                SCRYPT_OID,
                _encode_der_sequence(
                    _encode_der(DER_OCTET_STRING, salt),
                    _encode_der_integer(SCRYPT_COST),
                    _encode_der_integer(SCRYPT_BLOCK_SIZE),
                    _encode_der_integer(SCRYPT_PARALLELIZATION),
                ),
            ),
            _encode_der_sequence(AES_256_CBC_OID, _encode_der(DER_OCTET_STRING, iv)),
        ),
    )
    info = _encode_der_sequence(algorithm, _encode_der(DER_OCTET_STRING, encrypted_der))
    text = base64.b64encode(info).decode()
    lines = [
        text[i : i + PEM_LINE_LENGTH] for i in range(0, len(text), PEM_LINE_LENGTH)
    ]
    return '\n'.join(
        [
            '-----BEGIN ENCRYPTED PRIVATE KEY-----',
            *lines,
            '-----END ENCRYPTED PRIVATE KEY-----',
            '',
        ]
    ).encode()


class _PaddingError(Exception):
    pass


def _add_text(parent: etree._Element, name: str, text: str) -> None:
    """
    Add a child to `parent`, in the same namespace.
    """

    namespace = etree.QName(parent).namespace
    etree.SubElement(parent, f'{{{namespace}}}{name}').text = text


def _decrypt_aes_key(envelope: Envelope, private_key: RSAPrivateKey) -> bytes:
    try:
        return private_key.decrypt(base64.b64decode(envelope.encrypted_key), OAEP)
    except ValueError as e:
        raise WrongKeyError(
            'This private key does not match the one the submission was encrypted for'
        ) from e


def _decrypt_file(source: Path, target: Path, aes_key: bytes, iv: bytes) -> str:
    """
    Write the decrypted content of `source` to `target` and return its MD5.
    """

    decryptor = Cipher(AES(aes_key), CFB(iv)).decryptor()
    unpadder = PKCS7(AES.block_size).unpadder()
    digest = hashlib.md5(usedforsecurity=False)

    with source.open('rb') as source_file, target.open('wb') as target_file:
        while chunk := source_file.read(CHUNK_SIZE):
            content = unpadder.update(decryptor.update(chunk))
            digest.update(content)
            target_file.write(content)
        try:
            content = unpadder.update(decryptor.finalize()) + unpadder.finalize()
        except ValueError as e:
            raise _PaddingError from e
        digest.update(content)
        target_file.write(content)

    return digest.hexdigest()


def _decrypt_files(
    envelope: Envelope,
    aes_key: bytes,
    iv_scheme: IvScheme,
    get_encrypted_path: Callable[[str], Path],
    destination: Path,
) -> tuple[list[str], str]:
    """
    Decrypt every file of the submission and return the MD5 of each media file
    and the MD5 of the data.
    """

    ivs = _iterate_ivs(envelope.instance_id, aes_key, iv_scheme)
    media_digests = [
        _decrypt_file(
            get_encrypted_path(filename),
            destination / sanitize_filename(_remove_encrypted_suffix(filename)),
            aes_key,
            next(ivs),
        )
        for filename in envelope.media_filenames
    ]
    xml_digest = _decrypt_file(
        get_encrypted_path(envelope.xml_filename),
        destination / SUBMISSION_FILENAME,
        aes_key,
        next(ivs),
    )
    return media_digests, xml_digest


def _decrypt_signature(envelope: Envelope, private_key: RSAPrivateKey) -> bytes | None:
    """
    Return the MD5 that the client signed the submission with, or `None` when
    the envelope holds no usable signature.
    """

    if not envelope.encrypted_signature:
        return None
    try:
        return private_key.decrypt(base64.b64decode(envelope.encrypted_signature), OAEP)
    except ValueError:
        return None


def _encode_der(tag: int, content: bytes) -> bytes:
    """
    Return the DER encoding of a value: its tag, its length, then its content.
    """

    length = len(content)
    if length < 0x80:
        return bytes([tag, length]) + content
    size = (length.bit_length() + 7) // 8
    return bytes([tag, 0x80 | size]) + length.to_bytes(size, 'big') + content


def _encode_der_integer(value: int) -> bytes:
    """
    Return the DER encoding of a positive integer. A leading zero keeps it
    positive when its first bit is set.
    """

    return _encode_der(DER_INTEGER, value.to_bytes(value.bit_length() // 8 + 1, 'big'))


def _encode_der_sequence(*encoded_values: bytes) -> bytes:
    return _encode_der(DER_SEQUENCE, b''.join(encoded_values))


def _encode_like_forge(text: str) -> bytes:
    """
    Return the bytes that node-forge hashes when it is given a string that was
    not encoded to UTF-8 first.

    It reads the UTF-16 code units of the string four at a time, as if each one
    were a byte. The high byte of a unit spills over its neighbor, and over
    nothing for the fourth one.
    """

    utf16 = text.encode('utf-16-le')
    low_bytes = bytearray(utf16[::2])
    for position, high_byte in enumerate(utf16[1::2]):
        if high_byte and position % 4 != 3 and position + 1 < len(low_bytes):
            low_bytes[position + 1] ^= high_byte
    return bytes(low_bytes)


def _encrypt_file(source: Path | bytes, target: Path, aes_key: bytes, iv: bytes) -> str:
    """
    Write the encrypted content of `source` to `target` and return the MD5 of what
    was encrypted.
    """

    encryptor = Cipher(AES(aes_key), CFB(iv)).encryptor()
    padder = PKCS7(AES.block_size).padder()
    digest = hashlib.md5(usedforsecurity=False)

    with (
        (
            io.BytesIO(source) if isinstance(source, bytes) else source.open('rb')
        ) as source_file,
        target.open('wb') as target_file,
    ):
        while chunk := source_file.read(CHUNK_SIZE):
            digest.update(chunk)
            target_file.write(encryptor.update(padder.update(chunk)))
        target_file.write(encryptor.update(padder.finalize()) + encryptor.finalize())

    return digest.hexdigest()


def _encrypt_rsa(content: bytes, public_key: RSAPublicKey) -> str:
    return base64.b64encode(public_key.encrypt(content, OAEP)).decode()


def _get_iv_schemes(envelope: Envelope, aes_key: bytes) -> list[IvScheme]:
    """
    Return the schemes worth trying, the second one only when it gives a
    different vector to at least one file.
    """

    files_count = len(envelope.media_filenames) + 1
    standard_ivs, overflow_ivs = (
        [
            iv
            for _, iv in zip(
                range(files_count),
                _iterate_ivs(envelope.instance_id, aes_key, iv_scheme),
            )
        ]
        for iv_scheme in (IvScheme.STANDARD, IvScheme.ENKETO_OVERFLOW)
    )
    if standard_ivs == overflow_ivs:
        return [IvScheme.STANDARD]
    return [IvScheme.STANDARD, IvScheme.ENKETO_OVERFLOW]


def _get_result(
    envelope: Envelope,
    destination: Path,
    iv_scheme: IvScheme,
    signature_status: SignatureStatus,
) -> DecryptedSubmission:
    return DecryptedSubmission(
        directory=destination,
        media_filenames=[
            sanitize_filename(_remove_encrypted_suffix(filename))
            for filename in envelope.media_filenames
        ],
        iv_scheme=iv_scheme,
        signature_status=signature_status,
    )


def _is_xml(content: bytes) -> bool:
    try:
        parse_xml(content)
    except etree.XMLSyntaxError:
        return False
    return True


def _iterate_ivs(
    instance_id: str, aes_key: bytes, iv_scheme: IvScheme
) -> Iterator[bytes]:
    """
    Yield the initialization vector of each file, in the order in which they
    were encrypted.
    """

    seed = list(
        hashlib.md5(instance_id.encode() + aes_key, usedforsecurity=False).digest()
    )
    position = 0

    while True:
        seed[position % len(seed)] += 1
        position += 1
        iv = bytearray(value & 0xFF for value in seed)
        if iv_scheme == IvScheme.ENKETO_OVERFLOW:
            # node-forge packs four values into a 32-bit integer with XOR, so
            # the ninth bit lands on the previous byte, or nowhere for the first
            # byte of each integer
            for index, value in enumerate(seed):
                if value > 0xFF and index % 4:
                    iv[index - 1] ^= value >> 8
        yield bytes(iv)


def _matches_signature(
    envelope: Envelope,
    media_digests: list[str],
    xml_digest: str,
    xml: bytes,
    expected_digest: bytes,
) -> bool:
    """
    Compare the decrypted files with what the client signed.

    Before kobotoolbox/enketo#1422 (August 2025), Enketo did not encode the
    data to UTF-8 before hashing it. The signature of a submission with
    accents from that time only matches when it is computed the same way.
    """

    lines = [envelope.form_id]
    if envelope.version:
        lines.append(envelope.version)
    lines += [envelope.encrypted_key, envelope.instance_id]
    lines += [
        f'{_remove_encrypted_suffix(filename)}::{digest}'
        for filename, digest in zip(envelope.media_filenames, media_digests)
    ]
    xml_name = _remove_encrypted_suffix(envelope.xml_filename)

    signed_text = '\n'.join([*lines, f'{xml_name}::{xml_digest}']) + '\n'
    if _md5(signed_text.encode()) == expected_digest:
        return True

    try:
        forge_xml = _encode_like_forge(xml.decode())
    except UnicodeDecodeError:
        return False
    forge_digest = _md5(forge_xml).hex()
    signed_text = '\n'.join([*lines, f'{xml_name}::{forge_digest}']) + '\n'
    return _md5(_encode_like_forge(signed_text)) == expected_digest


def _md5(content: bytes) -> bytes:
    return hashlib.md5(content, usedforsecurity=False).digest()


def _remove_encrypted_suffix(filename: str) -> str:
    return filename.removesuffix(ENCRYPTED_SUFFIX)
