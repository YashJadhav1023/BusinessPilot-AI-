"""Encryption of third-party credentials at rest (AES-256-GCM).

Ciphertext layout: b"v1" + 12-byte nonce + ciphertext-with-tag. The associated data binds
each ciphertext to its tenant and provider, so a ciphertext copied into another tenant's
row (or another provider) does not decrypt. The key lives outside the database
(TOKEN_ENCRYPTION_KEY); losing it means reconnecting every integration.
"""

import base64
import binascii
import os
import uuid

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

_VERSION = b"v1"


class CryptoError(Exception):
    pass


def _key(encoded: str) -> bytes:
    try:
        key = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError):
        raise CryptoError("TOKEN_ENCRYPTION_KEY is not valid base64") from None
    if len(key) != 32:
        raise CryptoError("TOKEN_ENCRYPTION_KEY must decode to 32 bytes")
    return key


def _aad(tenant_id: uuid.UUID, provider: str) -> bytes:
    return f"{tenant_id}:{provider}".encode()


def encrypt(encoded_key: str, plaintext: str, *, tenant_id: uuid.UUID, provider: str) -> bytes:
    if not encoded_key:
        raise CryptoError("TOKEN_ENCRYPTION_KEY is not configured")
    nonce = os.urandom(12)
    ct = AESGCM(_key(encoded_key)).encrypt(nonce, plaintext.encode(), _aad(tenant_id, provider))
    return _VERSION + nonce + ct


def decrypt(encoded_key: str, blob: bytes, *, tenant_id: uuid.UUID, provider: str) -> str:
    if not encoded_key:
        raise CryptoError("TOKEN_ENCRYPTION_KEY is not configured")
    if not blob.startswith(_VERSION) or len(blob) < 2 + 12 + 16:
        raise CryptoError("Unknown ciphertext format")
    nonce, ct = blob[2:14], blob[14:]
    try:
        plain = AESGCM(_key(encoded_key)).decrypt(nonce, ct, _aad(tenant_id, provider))
    except InvalidTag:
        raise CryptoError("Ciphertext does not match this key, tenant or provider") from None
    return plain.decode()
