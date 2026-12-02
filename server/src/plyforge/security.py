import hashlib
import hmac
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError

_hasher = PasswordHasher()

# Verified against when a username is unknown, so a miss costs as long as a hit.
_DUMMY_HASH = _hasher.hash("plyforge-dummy-password")


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password_hash: str | None, password: str) -> bool:
    try:
        return _hasher.verify(password_hash or _DUMMY_HASH, password) and password_hash is not None
    except VerifyMismatchError, InvalidHashError:
        return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_secret() -> bytes:
    return secrets.token_bytes(32)


def keyed_hash(secret: bytes, token: str) -> bytes:
    """What the database stores in place of a bearer secret such as a cookie."""
    return hmac.new(secret, token.encode(), hashlib.sha256).digest()
