"""Username and password rules, and password hashing with Argon2.

Passwords are never logged or returned. Only the Argon2 hash is stored.
"""

from __future__ import annotations

import re

from argon2 import PasswordHasher
from argon2.exceptions import VerifyMismatchError

USERNAME_PATTERN = re.compile(r"^[A-Za-z0-9_]{3,20}$")
MIN_PASSWORD_LENGTH = 10

_hasher = PasswordHasher()


class CredentialError(ValueError):
    """A username or password does not meet the rules. The message is safe to show users."""


def validate_username(username: str) -> None:
    if not USERNAME_PATTERN.fullmatch(username):
        raise CredentialError("username must be 3-20 letters, digits or underscores")


def validate_password(password: str) -> None:
    if len(password) < MIN_PASSWORD_LENGTH:
        raise CredentialError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")


def hash_password(password: str) -> str:
    validate_password(password)
    return _hasher.hash(password)


def verify_password(password_hash: str, password: str) -> bool:
    try:
        return _hasher.verify(password_hash, password)
    except VerifyMismatchError:
        return False
