"""
Character editor: build the custom hero of a game, before it starts.

The API sits under the lobby's path: it changes lobby state, with the same revision and
host checks as every other lobby change.
"""

from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from app.domain.character_editor import CUSTOM_PROFESSIONS, editor_catalog
from app.runtime import GameLifecycle
from app.runtime.game_sessions import ensure_lobby_initialized, run_lobby_mutation
from app.runtime.registry import InMemoryGameRuntimeRegistry
from app.runtime.session import (
    RuntimeAccess,
    expected_revision_header,
    participant_token_header,
    resolve_runtime_access,
)


class SaveCustomHeroRequest(BaseModel):
    skills: list[str] = Field(..., max_length=8)
    look: str = CUSTOM_PROFESSIONS[0]


def build_charactereditor_router(runtime_registry: InMemoryGameRuntimeRegistry) -> APIRouter:
    router = APIRouter(prefix="/api/games/{game_id}/lobby/charactereditor",
                       tags=["Karak - character editor"])

    def access_for_game(game_id: str, token: str = Depends(participant_token_header)) -> RuntimeAccess:
        return resolve_runtime_access(registry=runtime_registry, game_id=game_id, participant_token=token)

    def response(access: RuntimeAccess, lobby_state: dict) -> dict:
        runtime = access.runtime
        in_lobby = runtime.lifecycle is GameLifecycle.LOBBY
        return {
            "ok": True,
            "game_id": runtime.game_id,
            "revision": runtime.revision,
            "custom_hero": lobby_state.get("custom_hero"),
            "can_edit": in_lobby and access.participant.participant_id == runtime.host_participant_id,
            "in_lobby": in_lobby,
        }

    def change(access: RuntimeAccess, revision: int, name: str, operation) -> dict:
        try:
            state = run_lobby_mutation(access=access, expected_revision=revision,
                                       command_name=name, operation=operation)
        except ValueError as e:
            raise HTTPException(status_code=400, detail=str(e))
        return response(access, state)

    @router.get("", summary="Editor rules, skills and the current custom hero")
    def get_editor(access: RuntimeAccess = Depends(access_for_game)):
        lobby_state = access.runtime.lobby.get_state() or ensure_lobby_initialized(access.runtime)
        return {**response(access, lobby_state), **editor_catalog()}

    @router.post("/save", summary="Build or rebuild the custom hero")
    def save(req: SaveCustomHeroRequest,
             access: RuntimeAccess = Depends(access_for_game),
             revision: int = Depends(expected_revision_header)):
        def operation():
            ensure_lobby_initialized(access.runtime)
            return access.runtime.lobby.set_custom_hero(req.skills, req.look)

        return change(access, revision, "lobby.set_custom_hero", operation)

    @router.post("/remove", summary="Remove the custom hero")
    def remove(access: RuntimeAccess = Depends(access_for_game),
               revision: int = Depends(expected_revision_header)):
        def operation():
            ensure_lobby_initialized(access.runtime)
            return access.runtime.lobby.remove_custom_hero()

        return change(access, revision, "lobby.remove_custom_hero", operation)

    return router
