import pytest

from app.security.credentials import (
    CredentialError,
    hash_password,
    validate_password,
    validate_username,
    verify_password,
)


@pytest.mark.parametrize("name", ["abc", "player_1", "A" * 20])
def test_valid_usernames_are_accepted(name: str) -> None:
    validate_username(name)


@pytest.mark.parametrize("name", ["ab", "A" * 21, "has space", "dash-name", "emoji😀", ""])
def test_invalid_usernames_are_refused(name: str) -> None:
    with pytest.raises(CredentialError):
        validate_username(name)


def test_password_needs_at_least_ten_characters() -> None:
    validate_password("x" * 10)
    with pytest.raises(CredentialError):
        validate_password("x" * 9)


def test_hash_is_not_the_password_and_verifies() -> None:
    stored = hash_password("correct horse")
    assert "correct horse" not in stored
    assert verify_password(stored, "correct horse")


def test_wrong_password_does_not_verify() -> None:
    stored = hash_password("correct horse")
    assert not verify_password(stored, "wrong horse!!")


def test_each_hash_is_salted() -> None:
    assert hash_password("same password") != hash_password("same password")


def test_hashing_refuses_short_password() -> None:
    with pytest.raises(CredentialError):
        hash_password("short")
