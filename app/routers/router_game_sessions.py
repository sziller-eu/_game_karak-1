from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field

from app.core.auth_dependencies import require_local_server_request
from app.core.lan_config import normalize_advertised_origin
from app.runtime.game_sessions import (
    create_runtime_session,
    creation_response,
    join_multiplayer_runtime,
    parse_participation_mode,
    run_lobby_mutation,
)
from app.runtime import GameLifecycle
from app.runtime.projections import project_runtime_state
from app.runtime.registry import InMemoryGameRuntimeRegistry
from app.runtime.session import (
    RuntimeAccess,
    expected_revision_header,
    participant_token_header,
    resolve_runtime_access,
)


class CreateGameRequest(BaseModel):
    participation_mode: Literal["hotseat", "multiplayer"] = "hotseat"
    display_name: str = Field(default="Local Admin", min_length=1, max_length=64)
    room_name: str | None = Field(default=None, max_length=40)
    advertised_origin: str | None = None


class JoinGameRequest(BaseModel):
    room_code: str = Field(..., min_length=1, max_length=64)
    display_name: str = Field(..., min_length=1, max_length=64)


def build_game_sessions_router(
    runtime_registry: InMemoryGameRuntimeRegistry,
    *,
    advertised_origin_candidates: tuple[str, ...] = (),
    restrict_creation_to_local: bool = False,
) -> APIRouter:
    router = APIRouter(prefix="/api/games", tags=["Karak - game sessions"])

    def access_for_game(game_id: str, token: str = Depends(participant_token_header)) -> RuntimeAccess:
        return resolve_runtime_access(
            registry=runtime_registry,
            game_id=game_id,
            participant_token=token,
        )

    def expected_revision_for_mutation(
        expected_revision: int = Depends(expected_revision_header),
    ) -> int:
        return expected_revision

    @router.post(
        "",
        summary="Create game runtime",
        description="Creates a Hotseat or Multiplayer runtime and returns the host participant token once.",
        dependencies=[Depends(require_local_server_request)] if restrict_creation_to_local else None,
    )
    def create_game(req: CreateGameRequest):
        try:
            selected_origin = normalize_advertised_origin(req.advertised_origin)
            if selected_origin and selected_origin not in advertised_origin_candidates:
                raise ValueError("Advertised origin must be one of this server's available addresses.")
            runtime, participant_token = create_runtime_session(
                registry=runtime_registry,
                participation_mode=parse_participation_mode(req.participation_mode),
                display_name=req.display_name,
                room_name=req.room_name,
                advertised_origin=selected_origin,
            )
            return creation_response(runtime, participant_token)
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @router.post(
        "/join",
        summary="Join multiplayer lobby",
        description="Creates a participant in an active multiplayer lobby resolved by room code.",
    )
    def join_game(req: JoinGameRequest):
        return join_multiplayer_runtime(
            registry=runtime_registry,
            room_code=req.room_code,
            display_name=req.display_name,
        )

    @router.get(
        "/joinable",
        summary="List joinable Multiplayer rooms",
        description="Returns safe discovery data for active Multiplayer lobbies on this server.",
    )
    def list_joinable_games():
        return {
            "ok": True,
            "rooms": runtime_registry.list_joinable_rooms(),
        }

    @router.get(
        "/{game_id}/state",
        summary="Get safe game-state projection",
        description="Returns the safe lobby participation projection for the requesting participant.",
    )
    def get_game_state(
        since_revision: int | None = None,
        access: RuntimeAccess = Depends(access_for_game),
    ):
        projection = project_runtime_state(access, since_revision=since_revision)
        if projection is None:
            return Response(status_code=204)
        return projection

    @router.post(
        "/{game_id}/leave",
        summary="Leave lobby",
        description="Removes the requesting ordinary participant from a lobby and revokes their credential.",
    )
    def leave_game(
        access: RuntimeAccess = Depends(access_for_game),
        expected_revision: int = Depends(expected_revision_for_mutation),
    ):
        participant_id = access.participant.participant_id

        def operation():
            if participant_id == access.runtime.host_participant_id:
                raise HTTPException(
                    status_code=409,
                    detail="Host must close the game; host transfer is not implemented.",
                )
            access.runtime.remove_participant(participant_id)
            return {
                "ok": True,
                "game_id": access.runtime.game_id,
                "participant_removed": True,
            }

        result = run_lobby_mutation(
            access=access,
            command_name="runtime.leave",
            operation=operation,
            expected_revision=expected_revision,
            require_host=False,
        )
        return {
            **result,
            "revision": access.runtime.revision,
        }

    @router.post(
        "/{game_id}/close",
        summary="Close game runtime",
        description="Closes one game runtime, revokes participant credentials, and removes its room-code lookup.",
    )
    def close_game(
        access: RuntimeAccess = Depends(access_for_game),
        expected_revision: int = Depends(expected_revision_for_mutation),
    ):
        def operation():
            if access.runtime.lifecycle is GameLifecycle.CLOSED:
                raise HTTPException(status_code=409, detail="Game runtime is already closed.")
            room_code = access.runtime.room_code
            access.runtime.lifecycle = GameLifecycle.CLOSED
            access.runtime.revoke_all_participant_credentials()
            if room_code:
                runtime_registry.remove_room_code(room_code)
            return {
                "ok": True,
                "game_id": access.runtime.game_id,
                "closed": True,
            }

        result = run_lobby_mutation(
            access=access,
            command_name="runtime.close",
            operation=operation,
            expected_revision=expected_revision,
        )
        return {
            **result,
            "revision": access.runtime.revision,
            "lifecycle": access.runtime.lifecycle.value,
        }

    return router
