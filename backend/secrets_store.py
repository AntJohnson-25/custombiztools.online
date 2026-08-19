"""
Local encryption for the user's API key.

Design note: production Windows builds should swap this for the
`keyring` library (Windows Credential Manager / DPAPI-backed) — that's
the stronger option since the OS itself protects the secret.
`keyring` has no backend in this Linux dev/test sandbox, so this module
uses a locally-generated Fernet key instead: same "never store plaintext"
guarantee, works cross-platform, and is a drop-in swap later.
"""
import os
from cryptography.fernet import Fernet
from database import get_app_dir

_KEY_FILE = os.path.join(get_app_dir(), ".keyfile")


def _get_fernet() -> Fernet:
    if os.path.exists(_KEY_FILE):
        with open(_KEY_FILE, "rb") as f:
            key = f.read()
    else:
        key = Fernet.generate_key()
        with open(_KEY_FILE, "wb") as f:
            f.write(key)
        try:
            os.chmod(_KEY_FILE, 0o600)
        except OSError:
            pass
    return Fernet(key)


def encrypt(value: str) -> str:
    return _get_fernet().encrypt(value.encode()).decode()


def decrypt(token: str) -> str:
    return _get_fernet().decrypt(token.encode()).decode()
