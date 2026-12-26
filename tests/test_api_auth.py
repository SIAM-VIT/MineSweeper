"""End to end: register, login, limits and browser origins, on PostgreSQL."""

from collections.abc import AsyncIterator

import httpx
import pytest
import pytest_asyncio
from pydantic import SecretStr

from app.api.server import create_app
from app.core.config import Settings, get_settings
from app.security.tokens import verify_token

pytestmark = pytest.mark.asyncio

PASSWORD = "correct-horse-1"
ORIGIN = "https://game.example"


def _settings(db_url: str, **overrides: object) -> Settings:
    values: dict[str, object] = {
        "database_url": SecretStr(db_url),
        "auth_attempts_per_window": 20,
        "allowed_origins": [ORIGIN],
        **overrides,
    }
    return get_settings().model_copy(update=values)


@pytest_asyncio.fixture
async def client(db_url: str) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(_settings(db_url))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        yield http
    await app.state.engine.dispose()


async def _register(client: httpx.AsyncClient, name: str = "Player_One") -> dict[str, str]:
    response = await client.post("/auth/register", json={"username": name, "password": PASSWORD})
    assert response.status_code == 201, response.text
    return response.json()


async def test_register_then_login_gives_a_token_for_that_user(client: httpx.AsyncClient) -> None:
    user = await _register(client)
    response = await client.post(
        "/auth/login", json={"username": "player_one", "password": PASSWORD}
    )
    assert response.status_code == 200
    body = response.json()
    assert body["token_type"] == "bearer"
    assert body["expires_in"] == 60 * 60
    assert (
        verify_token(body["access_token"], get_settings().jwt_secret.get_secret_value())
        == (user["id"])
    )


async def test_passwords_and_hashes_are_never_returned(client: httpx.AsyncClient) -> None:
    register = await client.post(
        "/auth/register", json={"username": "Hidden", "password": PASSWORD}
    )
    login = await client.post("/auth/login", json={"username": "Hidden", "password": PASSWORD})
    for response in (register, login):
        assert PASSWORD not in response.text
        assert "argon2" not in response.text


async def test_duplicate_name_ignoring_case_is_refused(client: httpx.AsyncClient) -> None:
    await _register(client, "Alpha_1")
    response = await client.post(
        "/auth/register", json={"username": "ALPHA_1", "password": PASSWORD}
    )
    assert response.status_code == 409


@pytest.mark.parametrize(
    "payload",
    [
        {"username": "ab", "password": PASSWORD},
        {"username": "bad name", "password": PASSWORD},
        {"username": "valid_name", "password": "short"},
    ],
)
async def test_invalid_credentials_are_refused(
    client: httpx.AsyncClient, payload: dict[str, str]
) -> None:
    response = await client.post("/auth/register", json=payload)
    assert response.status_code == 422


async def test_wrong_password_and_unknown_user_look_the_same(client: httpx.AsyncClient) -> None:
    await _register(client, "Known_User")
    wrong = await client.post(
        "/auth/login", json={"username": "Known_User", "password": "nope-nope-nope"}
    )
    unknown = await client.post(
        "/auth/login", json={"username": "Nobody_Here", "password": PASSWORD}
    )
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json()


async def test_login_attempts_are_limited(db_url: str) -> None:
    app = create_app(_settings(db_url, auth_attempts_per_window=2))
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://test"
    ) as http:
        statuses = []
        for _ in range(3):
            response = await http.post(
                "/auth/login", json={"username": "Target_1", "password": PASSWORD}
            )
            statuses.append(response.status_code)
    await app.state.engine.dispose()
    assert statuses == [401, 401, 429]


async def test_allowed_origin_gets_cors_headers(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/auth/login",
        json={"username": "x_user_1", "password": PASSWORD},
        headers={"Origin": ORIGIN},
    )
    assert response.headers.get("access-control-allow-origin") == ORIGIN


async def test_other_origin_gets_no_cors_headers(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/auth/login",
        json={"username": "x_user_2", "password": PASSWORD},
        headers={"Origin": "https://evil.example"},
    )
    assert "access-control-allow-origin" not in response.headers


async def test_preflight_from_other_origin_is_refused(client: httpx.AsyncClient) -> None:
    response = await client.options(
        "/auth/login",
        headers={
            "Origin": "https://evil.example",
            "Access-Control-Request-Method": "POST",
        },
    )
    assert "access-control-allow-origin" not in response.headers
