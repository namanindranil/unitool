"""Encryption of stored credentials (users' Jira tokens, Kapture passwords, and later Claude keys).

Every value is sealed on its own, and the result says how to open it:

- ``v2.kms.<wrapped data key>.<nonce+ciphertext>``: envelope encryption with AWS KMS (staging and production). Each
  value gets its own 256-bit data key from KMS GenerateDataKey and is sealed with AES-256-GCM; only the KMS-wrapped
  copy of the data key is stored, so the database alone is useless without the KMS key, and every unwrap is logged
  by AWS CloudTrail.
- ``v2.local.<key id>.<nonce+ciphertext>``: AES-256-GCM with a key derived (HKDF-SHA256) from a local keyring entry
  (development and the pilot). ENC_KEYS lists keys by id, newest first; older keys keep opening old values until they
  are re-sealed.
- a bare Fernet token: values sealed before key ids existed (the pilot); opened with the "k1" key (ENC_KEY). Never
  written any more.

AES-GCM authenticates the scheme and key id as associated data, so a value cannot be moved to another key slot.

Rotation: add a new key (or a new KMS key), restart, then run ``python -m platform_api.rotate_keys`` to re-seal
every stored value with the current key. Values are re-sealed in place and nothing is ever written in clear text.
"""
from __future__ import annotations

import base64
import os
import threading
from collections import OrderedDict
from typing import Any

from cryptography.exceptions import InvalidTag
from cryptography.fernet import Fernet, InvalidToken
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

ENCRYPTION_CONTEXT = {"app": "unitool", "purpose": "stored-credentials"}
_CACHE_SIZE = 512


class VaultError(RuntimeError):
    """A value could not be sealed or opened. The message never contains the value."""


class Vault:
    """seal(text) -> stored string; open(stored string) -> text."""

    def __init__(self, key: str = "", *, keys: dict[str, str] | None = None, primary: str | None = None,
                 kms_key_id: str = "", kms_client: Any = None) -> None:
        ring = dict(keys or {})
        if key and "k1" not in ring:
            ring["k1"] = key
        if not ring and not kms_key_id:
            raise VaultError("no encryption key configured (ENC_KEY, ENC_KEYS or KMS_KEY_ID)")
        self._legacy = {kid: Fernet(k.encode()) for kid, k in ring.items()}     # validates the keys too
        self._ring = {kid: AESGCM(_derive(k)) for kid, k in ring.items()}
        self._primary = primary or (next(iter(ring)) if ring else "")
        self._kms_key_id = kms_key_id
        self._kms = kms_client
        self._dk_cache: OrderedDict[bytes, AESGCM] = OrderedDict()
        self._lock = threading.Lock()

    @classmethod
    def from_settings(cls, s: Any) -> Vault:
        keys = dict(s.enc_keys) if getattr(s, "enc_keys", None) else {}
        return cls(s.enc_key, keys=keys, primary=next(iter(keys)) if keys else None,
                   kms_key_id=getattr(s, "kms_key_id", ""))

    @property
    def current_scheme(self) -> str:
        return f"kms:{self._kms_key_id}" if self._kms_key_id else f"local:{self._primary}"

    # ---------- sealing ----------

    def seal(self, plain: str) -> str:
        if self._kms_key_id:
            resp = self._kms_client().generate_data_key(KeyId=self._kms_key_id, KeySpec="AES_256",
                                                        EncryptionContext=ENCRYPTION_CONTEXT)
            wrapped = _b64(resp["CiphertextBlob"])
            return f"v2.kms.{wrapped}.{_gcm_seal(AESGCM(resp['Plaintext']), plain, b'v2.kms')}"
        aad = f"v2.local.{self._primary}".encode()
        return f"v2.local.{self._primary}.{_gcm_seal(self._ring[self._primary], plain, aad)}"

    def open(self, sealed: str) -> str:
        try:
            if sealed.startswith("v2.kms."):
                wrapped, body = sealed[len("v2.kms."):].split(".", 1)
                return _gcm_open(self._data_key(_unb64(wrapped)), body, b"v2.kms")
            if sealed.startswith("v2.local."):
                kid, body = sealed[len("v2.local."):].split(".", 1)
                if kid not in self._ring:
                    raise VaultError(f"stored value uses key {kid!r}, which is not configured")
                return _gcm_open(self._ring[kid], body, f"v2.local.{kid}".encode())
            if "k1" not in self._legacy:
                raise VaultError("stored value predates key ids and needs the k1 key (ENC_KEY)")
            return self._legacy["k1"].decrypt(sealed.encode()).decode()
        except (InvalidToken, InvalidTag, ValueError) as exc:
            raise VaultError("stored value could not be opened (wrong key or tampered)") from exc

    def needs_reseal(self, sealed: str) -> bool:
        """True if the value was not sealed with the current key or scheme."""
        if self._kms_key_id:
            return not sealed.startswith("v2.kms.")       # KMS rotates its own backing keys
        return not sealed.startswith(f"v2.local.{self._primary}.")

    # ---------- KMS ----------

    def _kms_client(self) -> Any:
        if self._kms is None:
            import boto3
            self._kms = boto3.client("kms")
        return self._kms

    def _data_key(self, wrapped: bytes) -> AESGCM:
        with self._lock:
            cached = self._dk_cache.get(wrapped)
            if cached is not None:
                self._dk_cache.move_to_end(wrapped)
                return cached
        resp = self._kms_client().decrypt(CiphertextBlob=wrapped, EncryptionContext=ENCRYPTION_CONTEXT)
        key = AESGCM(resp["Plaintext"])
        with self._lock:
            self._dk_cache[wrapped] = key
            while len(self._dk_cache) > _CACHE_SIZE:
                self._dk_cache.popitem(last=False)
        return key


def _derive(fernet_key: str) -> bytes:
    """A 256-bit AES-GCM key derived from a keyring entry, separate from the entry's legacy Fernet use."""
    material = base64.urlsafe_b64decode(fernet_key.encode())
    return HKDF(algorithm=hashes.SHA256(), length=32, salt=None, info=b"unitool v2 aes-256-gcm").derive(material)


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode().rstrip("=")


def _unb64(text: str) -> bytes:
    return base64.urlsafe_b64decode(text + "=" * (-len(text) % 4))


def _gcm_seal(key: AESGCM, plain: str, aad: bytes) -> str:
    nonce = os.urandom(12)
    return _b64(nonce + key.encrypt(nonce, plain.encode(), aad))


def _gcm_open(key: AESGCM, body: str, aad: bytes) -> str:
    raw = _unb64(body)
    return key.decrypt(raw[:12], raw[12:], aad).decode()


def parse_keyring(value: str) -> dict[str, str]:
    """ENC_KEYS="k2:<fernet key>,k1:<fernet key>" -> {"k2": ..., "k1": ...} (newest first)."""
    ring: dict[str, str] = {}
    for part in (p.strip() for p in value.split(",") if p.strip()):
        kid, _, key = part.partition(":")
        if not kid or not key or not kid.replace("-", "").replace("_", "").isalnum():
            raise VaultError("ENC_KEYS must look like id:key,id:key")
        ring[kid] = key
    return ring
