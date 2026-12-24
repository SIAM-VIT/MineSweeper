"""REST endpoints: the lobby, match information and health.

Match information carries no cell data while a match is running. Results appear only once it
has finished.
"""

from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel

from app.engine.match import Match
from app.runtime.lobby import SEATS, AlreadySeated, Lobby
from app.security.tokens import TokenError, verify_token

router = APIRouter(tags=["rest"])
FINISHED = frozenset({"ended", "aborted"})


class LobbyEntry(BaseModel):
    match_id: str
    seats_taken: int
    seats_total: int


class LobbyList(BaseModel):
    matches: list[LobbyEntry]


class JoinResponse(BaseModel):
    match_id: str
    seats_taken: int
    seats_total: int
    started: bool


class MatchView(BaseModel):
    match_id: str
    status: str
    players: list[str]
    results: dict[str, Any] | None


class Health(BaseModel):
    status: str
    active_matches: int
    connected_players: int


def _unauthorized() -> HTTPException:
    return HTTPException(
        status_code=401, detail="login required", headers={"WWW-Authenticate": "Bearer"}
    )


def _current_user(request: Request) -> str:
    scheme, _, token = request.headers.get("authorization", "").partition(" ")
    if scheme.lower() != "bearer" or not token:
        raise _unauthorized()
    settings = request.app.state.settings
    try:
        return verify_token(token, settings.jwt_secret.get_secret_value())
    except TokenError as exc:
        raise _unauthorized() from exc


def _lobby(request: Request) -> Lobby:
    lobby: Lobby = request.app.state.lobby
    return lobby


def _results(match: Match) -> dict[str, Any]:
    ending: dict[str, Any] = next(
        (e.payload for e in reversed(match.events) if e.type == "match_end"), {}
    )
    results: dict[str, Any] = {
        "outcome": ending.get("result", "aborted"),
        "cells": {uid: match.owned_count(uid) for uid in match.players},
    }
    for key in ("winner", "tied"):
        if key in ending:
            results[key] = ending[key]
    return results


@router.get("/lobby", response_model=LobbyList)
async def list_lobby(request: Request) -> LobbyList:
    rooms = _lobby(request).listing()
    return LobbyList(
        matches=[
            LobbyEntry(match_id=r.match_id, seats_taken=len(r.players), seats_total=SEATS)
            for r in rooms
        ]
    )


@router.post("/lobby/join", response_model=JoinResponse)
async def join_lobby(request: Request) -> JoinResponse:
    user_id = _current_user(request)
    try:
        result = await _lobby(request).join(user_id)
    except AlreadySeated as exc:
        raise HTTPException(status_code=409, detail="already in a lobby or match") from exc
    return JoinResponse(
        match_id=result.match_id,
        seats_taken=result.seats_taken,
        seats_total=SEATS,
        started=result.started,
    )


@router.get("/matches/{match_id}", response_model=MatchView)
async def match_info(match_id: str, request: Request) -> MatchView:
    runtime = request.app.state.registry.get(match_id)
    if runtime is not None:
        status = runtime.status
        return MatchView(
            match_id=match_id,
            status=status,
            players=list(runtime.match.players),
            results=_results(runtime.match) if status in FINISHED else None,
        )
    room = _lobby(request).room(match_id)
    if room is not None:
        return MatchView(match_id=match_id, status="filling", players=room.players, results=None)
    raise HTTPException(status_code=404, detail="match not found")


@router.get("/health", response_model=Health)
async def health(request: Request) -> Health:
    return Health(
        status="ok",
        active_matches=request.app.state.registry.active_count(),
        connected_players=len(request.app.state.connections),
    )