import base64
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


def seal(secret: bytes, payload: bytes) -> str:
    """`payload` with a keyed hash, so a value the browser holds comes back unchanged."""
    mac = hmac.new(secret, payload, hashlib.sha256).digest()
    return f"{_b64(payload)}.{_b64(mac)}"


def unseal(secret: bytes, value: str) -> bytes | None:
    """The payload `seal` sealed, or None if the value was changed or isn't one."""
    encoded, _, mac = value.partition(".")
    try:
        payload = base64.urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4))
    except ValueError:
        return None
    expected = hmac.new(secret, payload, hashlib.sha256).digest()
    return payload if hmac.compare_digest(_b64(expected), mac) else None


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b"=").decode()
