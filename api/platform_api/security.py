from __future__ import annotations

from cryptography.fernet import Fernet


class Vault:
    """Encrypts users' own write credentials (Jira API tokens) at rest."""

    def __init__(self, key: str):
        self._f = Fernet(key.encode())

    def seal(self, plain: str) -> str:
        return self._f.encrypt(plain.encode()).decode()

    def open(self, sealed: str) -> str:
        return self._f.decrypt(sealed.encode()).decode()
