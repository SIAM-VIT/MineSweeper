"""Messages sent over the WebSocket. Every incoming message is checked against these models.

Unknown fields and unknown message types are refused, so a typo or an older client fails
loudly instead of being half understood.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

PROTOCOL_VERSION = 1
SUPPORTED_VERSIONS = frozenset({PROTOCOL_VERSION})


class InvalidMessage(Exception):
    """The message is not valid JSON, has an unknown type, or has a bad or extra field."""


class _Message(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Auth(_Message):
    type: Literal["auth"]
    token: str = Field(min_length=1, max_length=2048)
    protocol_version: int


class SelectCell(_Message):
    type: Literal["select_cell"]
    cell: tuple[int, int]
    difficulty: str = Field(max_length=16)


class SubmitAnswer(_Message):
    type: Literal["submit_answer"]
    attempt_id: str = Field(min_length=1, max_length=64)
    answer: str = Field(max_length=64)


class CancelAttempt(_Message):
    type: Literal["cancel_attempt"]
    attempt_id: str = Field(min_length=1, max_length=64)


class Pong(_Message):
    type: Literal["pong"]
    ts: int


ClientMessage = Annotated[
    SelectCell | SubmitAnswer | CancelAttempt | Pong, Field(discriminator="type")
]

_auth_adapter: TypeAdapter[Auth] = TypeAdapter(Auth)
_client_adapter: TypeAdapter[ClientMessage] = TypeAdapter(ClientMessage)


def parse_auth(text: str) -> Auth:
    try:
        return _auth_adapter.validate_json(text)
    except ValidationError as exc:
        raise InvalidMessage(str(exc)) from exc


def parse_client_message(text: str) -> SelectCell | SubmitAnswer | CancelAttempt | Pong:
    try:
        return _client_adapter.validate_json(text)
    except ValidationError as exc:
        raise InvalidMessage(str(exc)) from exc
