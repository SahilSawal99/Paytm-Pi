"""Hashing of passwords and API keys, and session tokens."""

import hashlib
from datetime import UTC, datetime
from uuid import UUID

import jwt
from anyio import CapacityLimiter, to_thread
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

ALGORITHM = "HS256"

_hasher = PasswordHasher()  # Argon2id with the library's recommended settings
# Each hash uses about 64 MB, so cap how many run at once.
_hash_limiter = CapacityLimiter(4)
# Checked when the email is unknown, so both cases take the same time.
_DUMMY_HASH = _hasher.hash("no such user")


async def hash_password(password: str) -> str:
    return await to_thread.run_sync(_hasher.hash, password, limiter=_hash_limiter)


async def verify_password(password: str, password_hash: str | None) -> bool:
    def check() -> bool:
        try:
            return _hasher.verify(password_hash or _DUMMY_HASH, password)
        except (VerificationError, InvalidHashError):
            return False

    matches = await to_thread.run_sync(check, limiter=_hash_limiter)
    return matches and password_hash is not None


def hash_api_key(key: str) -> str:
    # Keys are long and random, so a fast hash is safe here, unlike for passwords.
    return hashlib.sha256(key.encode()).hexdigest()


def create_session_token(session_id: UUID, secret: str, expires_at: datetime) -> str:
    claims = {"jti": str(session_id), "iat": datetime.now(UTC), "exp": expires_at}
    return jwt.encode(claims, secret, algorithm=ALGORITHM)


def read_session_token(token: str, secret: str) -> UUID | None:
    """The session ID, or None if the token is expired, altered or malformed."""
    try:
        claims = jwt.decode(
            token, secret, algorithms=[ALGORITHM], options={"require": ["jti", "exp"]}
        )
        return UUID(claims["jti"])
    except (jwt.InvalidTokenError, ValueError):
        return None
