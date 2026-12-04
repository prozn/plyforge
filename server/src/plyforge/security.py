import hashlib
import hmac
import secrets

import anyio
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerifyMismatchError


class Passwords:
    """Hashes and checks passwords with Argon2, off the event loop. `hasher` sets the
    cost: Argon2's recommended defaults unless given."""

    def __init__(self, hasher: PasswordHasher | None = None) -> None:
        self._hasher = hasher or PasswordHasher()
        # Verified against when a username is unknown, so a miss costs as long as a hit.
        self._dummy_hash = self._hasher.hash("plyforge-dummy-password")

    async def hash(self, password: str) -> str:
        return await anyio.to_thread.run_sync(self._hasher.hash, password)

    async def verify(self, password_hash: str | None, password: str) -> bool:
        return await anyio.to_thread.run_sync(self._verify, password_hash, password)

    def _verify(self, password_hash: str | None, password: str) -> bool:
        try:
            return (
                self._hasher.verify(password_hash or self._dummy_hash, password)
                and password_hash is not None
            )
        except VerifyMismatchError, InvalidHashError:
            return False


def new_token() -> str:
    return secrets.token_urlsafe(32)


def new_secret() -> bytes:
    return secrets.token_bytes(32)


def keyed_hash(secret: bytes, token: str) -> bytes:
    """What the database stores in place of a bearer secret such as a cookie."""
    return hmac.new(secret, token.encode(), hashlib.sha256).digest()
