import pytest

from app.security.origins import is_allowed_origin

ALLOWED = ["https://game.example"]


def test_listed_origin_is_allowed() -> None:
    assert is_allowed_origin("https://game.example", ALLOWED)


@pytest.mark.parametrize(
    "origin",
    [
        None,
        "",
        "null",
        "https://evil.example",
        "https://game.example.evil.example",
        "http://game.example",
        "https://game.example/",
    ],
)
def test_other_origins_are_refused(origin: str | None) -> None:
    assert not is_allowed_origin(origin, ALLOWED)
