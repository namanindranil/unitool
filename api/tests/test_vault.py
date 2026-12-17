"""Stored-credential encryption: local keyring with ids, AES-256-GCM, legacy values, KMS envelopes, rotation."""
import pytest
from cryptography.fernet import Fernet


def keys(n=2):
    return [Fernet.generate_key().decode() for _ in range(n)]


def test_local_seal_open_and_format():
    from platform_api.security import Vault
    k1, = keys(1)
    v = Vault(k1)
    sealed = v.seal("jira-token-123")
    assert sealed.startswith("v2.local.k1.") and "jira-token-123" not in sealed
    assert v.open(sealed) == "jira-token-123"
    assert v.seal("same") != v.seal("same")                 # fresh nonce every time


def test_pilot_values_sealed_before_key_ids_still_open():
    from platform_api.security import Vault
    k1, = keys(1)
    legacy = Fernet(k1.encode()).encrypt(b"old-kapture-password").decode()
    v = Vault(k1)
    assert v.open(legacy) == "old-kapture-password"
    assert v.needs_reseal(legacy)


def test_tampering_and_key_slot_swaps_are_detected():
    from platform_api.security import Vault, VaultError
    k1, k2 = keys()
    v = Vault(keys={"k2": k2, "k1": k1})
    sealed = v.seal("secret")
    body = sealed.split(".", 3)[3]
    flipped = sealed[:-2] + ("A" if sealed[-2] != "A" else "B") + sealed[-1]
    with pytest.raises(VaultError, match="wrong key or tampered"):
        v.open(flipped)
    with pytest.raises(VaultError, match="wrong key or tampered"):
        v.open(f"v2.local.k1.{body}")                         # same bytes presented as another key's value
    with pytest.raises(VaultError, match="not configured"):
        v.open(f"v2.local.k9.{body}")


def test_rotation_reseals_with_the_newest_key(app):
    from fastapi.testclient import TestClient

    from platform_api.db import JiraCredential, KaptureCredential, SessionLocal, User
    from platform_api.rotate_keys import rotate
    from platform_api.security import Vault
    old, new = keys()
    with TestClient(app):
        pass
    with SessionLocal() as db:
        u = User(email="rot@unicommerce.com", name="R")
        db.add(u)
        db.flush()
        legacy = Fernet(old.encode()).encrypt(b"kap-pass").decode()
        db.add(KaptureCredential(user_id=u.id, username="rot", password_enc=legacy))
        db.add(JiraCredential(user_id=u.id, email="rot@unicommerce.com", token_enc=Vault(old).seal("jira-tok")))
        db.commit()
        v = Vault(keys={"k2": new, "k1": old})
        before = rotate(db, v, dry_run=True)
        assert before["resealed"] >= 2
        rotate(db, v)
        kc = db.get(KaptureCredential, u.id)
        jc = db.get(JiraCredential, u.id)
        assert kc.password_enc.startswith("v2.local.k2.") and jc.token_enc.startswith("v2.local.k2.")
        newonly = Vault(keys={"k2": new})                       # old key can now be removed
        assert newonly.open(kc.password_enc) == "kap-pass" and newonly.open(jc.token_enc) == "jira-tok"
        assert rotate(db, v, dry_run=True)["resealed"] == 0      # nothing left


@pytest.fixture
def kms():
    import boto3
    from moto import mock_aws
    with mock_aws():
        client = boto3.client("kms", region_name="ap-south-1")
        key_id = client.create_key(Description="unitool test")["KeyMetadata"]["KeyId"]
        yield client, key_id


def test_kms_envelope_encryption(kms):
    from platform_api.security import ENCRYPTION_CONTEXT, Vault, VaultError
    client, key_id = kms
    v = Vault(kms_key_id=key_id, kms_client=client)
    sealed = v.seal("jira-token-xyz")
    assert sealed.startswith("v2.kms.") and "jira-token-xyz" not in sealed
    assert v.open(sealed) == "jira-token-xyz"
    assert not v.needs_reseal(sealed)
    wrapped = sealed.split(".")[2]
    other = Vault(kms_key_id=key_id, kms_client=client)
    assert other.open(sealed) == "jira-token-xyz"               # any process with KMS access can open it
    import base64
    blob = base64.urlsafe_b64decode(wrapped + "=" * (-len(wrapped) % 4))
    with pytest.raises(Exception):                              # the data key is bound to Unitool's context
        client.decrypt(CiphertextBlob=blob, EncryptionContext={**ENCRYPTION_CONTEXT, "purpose": "other"})
    with pytest.raises(VaultError):
        v.open(sealed[:-3] + "AAA")


def test_switching_to_kms_reseals_local_values(kms):
    from platform_api.security import Vault
    client, key_id = kms
    k1, = keys(1)
    local = Vault(k1).seal("token-from-the-pilot")
    v = Vault(k1, kms_key_id=key_id, kms_client=client)
    assert v.needs_reseal(local) and v.open(local) == "token-from-the-pilot"
    assert v.seal("new").startswith("v2.kms.")


def test_keyring_parsing():
    from platform_api.security import VaultError, parse_keyring
    k1, k2 = keys()
    assert list(parse_keyring(f"k2:{k2}, k1:{k1}")) == ["k2", "k1"]
    with pytest.raises(VaultError):
        parse_keyring("no-colon-here")
