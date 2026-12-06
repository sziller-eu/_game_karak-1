from __future__ import annotations

from collections.abc import Callable
from typing import Literal, TypeVar

from fastapi import HTTPException

from app.runtime.game_runtime import (
    GameLifecycle,
    GameRuntime,
    Participant,
    ParticipationMode,
    normalize_display_name,
)
from app.runtime.registry import InMemoryGameRuntimeRegistry, normalize_room_code
from app.runtime.session import RuntimeAccess

T = TypeVar("T")


def serialize_participant(participant: Participant) -> dict:
    """Serialize participant membership without credentials."""

    return participant.to_safe_dict()


def create_runtime_session(
    *,
    registry: InMemoryGameRuntimeRegistry,
    participation_mode: ParticipationMode,
    display_name: str,
    room_name: str | None = None,
    advertised_origin: str | None = None,
) -> tuple[GameRuntime, str]:
    """Create and register one runtime for a supported participation mode."""

    host_display_name = normalize_display_name(display_name)
    if participation_mode is ParticipationMode.HOTSEAT:
        runtime, raw_token = registry.create_runtime(host_display_name=host_display_name)
        ensure_lobby_initialized(runtime)
        return runtime, raw_token
    if participation_mode is ParticipationMode.MULTIPLAYER:
        cleaned_room_name = registry.ensure_room_name_available(room_name) if room_name else None
        runtime, raw_token = registry.create_multiplayer_runtime(
            host_display_name=host_display_name,
            room_name=cleaned_room_name,
            advertised_origin=advertised_origin,
        )
        ensure_lobby_initialized(runtime)
        return runtime, raw_token
    raise ValueError("Unsupported participation mode.")


def creation_response(runtime: GameRuntime, participant_token: str) -> dict:
    """Create the participant-token response envelope used by create/join."""

    participant = runtime.participants[runtime.host_participant_id]
    return {
        "ok": True,
        "game_id": runtime.game_id,
        "room_code": runtime.room_code,
        "room_name": runtime.room_name,
        "advertised_origin": runtime.advertised_origin,
        "participant_token": participant_token,
        "participant": serialize_participant(participant),
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "revision": runtime.revision,
    }


def ensure_lobby_initialized(runtime: GameRuntime) -> dict:
    """Ensure runtime-scoped lobby state exists without touching DungeonGraph."""

    current_lobby = runtime.lobby.get_state()
    if current_lobby is not None:
        return current_lobby
    mode = runtime.participation_mode.value
    host = runtime.participants[runtime.host_participant_id]
    from app.services.lobby import LobbyState, build_default_runtime_config

    runtime.lobby.state = LobbyState(
        session_id=runtime.game_id,
        mode=mode,
        admin_name=host.display_name,
        players=[],
        started=False,
        runtime_config=build_default_runtime_config(),
        next_player_nr=1,
    )
    return runtime.lobby.get_state() or {}


def lobby_player_exists(runtime: GameRuntime, player_id: str) -> bool:
    lobby = runtime.lobby.get_state() or {}
    cleaned = str(player_id or "").strip()
    return any(player.get("player_id") == cleaned for player in lobby.get("players", []))


def require_lobby_lifecycle(runtime: GameRuntime) -> None:
    if runtime.lifecycle is not GameLifecycle.LOBBY:
        raise HTTPException(status_code=409, detail="Lobby mutation is only supported before gameplay starts.")


def require_runtime_host(access: RuntimeAccess) -> None:
    if access.participant.participant_id != access.runtime.host_participant_id:
        raise HTTPException(status_code=403, detail="Game host authority required.")


def calculate_lobby_start_readiness(runtime: GameRuntime) -> dict:
    """Calculate authoritative lobby start readiness without mutating runtime state."""

    reasons: list[dict[str, str]] = []

    def block(code: str, message: str) -> None:
        reasons.append({"code": code, "message": message})

    lobby = runtime.lobby.get_state() or {}
    players = lobby.get("players", [])
    participants = list(runtime.participants.values())

    if runtime.lifecycle is not GameLifecycle.LOBBY:
        block("not_lobby", "Game can only be started from the lobby.")

    if runtime.lifecycle in {GameLifecycle.FAULTED, GameLifecycle.CLOSED}:
        block("runtime_unavailable", "Game runtime is not available.")

    if not runtime.lobby.can_start_game():
        if not players:
            block("no_player_seats", "At least one player seat is required.")
        for player in players:
            if not player.get("profession"):
                block(
                    "missing_profession",
                    f"{player.get('display_name') or player.get('player_id') or 'A player'} has no profession.",
                )

    if runtime.participation_mode is ParticipationMode.MULTIPLAYER:
        if len(participants) < 2:
            block("too_few_participants", "At least two participants are required.")
        if len(players) < 2:
            block("too_few_player_seats", "At least two player seats are required.")

        player_ids = {
            str(player.get("player_id") or "").strip()
            for player in players
            if str(player.get("player_id") or "").strip()
        }
        assigned_seats = runtime.seat_ownership.to_safe_dict()

        for player in players:
            player_id = str(player.get("player_id") or "").strip()
            if player_id and runtime.seat_ownership.owner_of(player_id) is None:
                block(
                    "unassigned_player_seat",
                    f"{player.get('display_name') or player_id} is not assigned to a participant.",
                )

        for participant in participants:
            owned_existing_seats = [
                seat_id
                for seat_id in runtime.seat_ownership.seats_owned_by(participant.participant_id)
                if seat_id in player_ids
            ]
            if not owned_existing_seats:
                block(
                    "participant_without_seat",
                    f"{participant.display_name} must own a player seat.",
                )

        host_owned_existing_seats = [
            seat_id
            for seat_id in runtime.seat_ownership.seats_owned_by(runtime.host_participant_id)
            if seat_id in player_ids
        ]
        if not host_owned_existing_seats:
            block("host_without_seat", "The host must own a player seat.")

        unknown_assigned_seats = sorted(set(assigned_seats) - player_ids)
        if unknown_assigned_seats:
            block("unknown_assigned_seat", "Seat ownership contains a player seat that is no longer in the lobby.")

    return {
        "ready": not reasons,
        "blocking_reasons": reasons,
    }


def run_lobby_mutation(
    *,
    access: RuntimeAccess,
    expected_revision: int,
    command_name: str,
    operation: Callable[[], T],
    require_host: bool = True,
) -> T:
    """Run one lobby mutation under lock with revision/lifecycle/authority checks."""

    runtime = access.runtime
    with runtime.lock:
        if runtime.lifecycle is GameLifecycle.FAULTED:
            raise HTTPException(status_code=409, detail="Game runtime is faulted.")
        if expected_revision != runtime.revision:
            from app.runtime.session import RevisionConflict

            raise RevisionConflict(current_revision=runtime.revision)
        require_lobby_lifecycle(runtime)
        if require_host:
            require_runtime_host(access)
        try:
            result = operation()
        except HTTPException:
            raise
        except ValueError:
            raise
        except Exception as exc:
            runtime.mark_faulted(category=command_name, message=str(exc))
            runtime.increment_revision()
            raise
        runtime.increment_revision()
        return result


def join_response(runtime: GameRuntime, participant: Participant, participant_token: str) -> dict:
    return {
        "ok": True,
        "game_id": runtime.game_id,
        "room_code": runtime.room_code,
        "room_name": runtime.room_name,
        "advertised_origin": runtime.advertised_origin,
        "participant_token": participant_token,
        "participant": serialize_participant(participant),
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "revision": runtime.revision,
    }


def join_multiplayer_runtime(
    *,
    registry: InMemoryGameRuntimeRegistry,
    room_code: str,
    display_name: str,
) -> dict:
    """Join one active multiplayer lobby through its room code."""

    normalized_room_code = normalize_room_code(room_code)
    if not normalized_room_code:
        raise HTTPException(status_code=404, detail="Room code not found.")

    try:
        runtime = registry.resolve_room_code(normalized_room_code)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Room code not found.") from exc

    try:
        cleaned_display_name = normalize_display_name(display_name)

        def operation() -> tuple[Participant, str]:
            if runtime.participation_mode is not ParticipationMode.MULTIPLAYER:
                raise HTTPException(status_code=409, detail="This game is not joinable.")
            if runtime.lifecycle is not GameLifecycle.LOBBY:
                raise HTTPException(status_code=409, detail="This game is not accepting lobby joins.")
            ensure_lobby_initialized(runtime)
            participant, raw_token = runtime.add_participant(display_name=cleaned_display_name)
            return participant, raw_token

        host_access = RuntimeAccess(runtime=runtime, participant=runtime.participants[runtime.host_participant_id])
        participant, raw_token = run_lobby_mutation(
            access=host_access,
            command_name="runtime.join",
            operation=operation,
            expected_revision=runtime.revision,
            require_host=False,
        )
        return join_response(runtime, participant, raw_token)
    except HTTPException:
        raise
    except ValueError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc


def project_lobby_participation(access: RuntimeAccess) -> dict:
    """Return one safe lobby participant projection for the requesting participant."""

    runtime = access.runtime
    with runtime.lock:
        is_host = access.participant.participant_id == runtime.host_participant_id
        is_lobby = runtime.lifecycle is GameLifecycle.LOBBY
        start_readiness = calculate_lobby_start_readiness(runtime)
        can_start_game = (
            is_host
            and is_lobby
            and start_readiness["ready"]
        )
        participants = [
            serialize_participant(participant)
            for participant in sorted(
                runtime.participants.values(),
                key=lambda item: (not item.is_host, item.display_name.casefold(), item.participant_id),
            )
        ]
        owner_by_id = runtime.participants
        lobby = runtime.lobby.get_state() or {}
        safe_lobby = {
            **lobby,
            "players": [
                {
                    **player,
                    "owner_participant_id": runtime.seat_ownership.owner_of(player.get("player_id")),
                    "owner_display_name": (
                        owner_by_id[runtime.seat_ownership.owner_of(player.get("player_id"))].display_name
                        if runtime.seat_ownership.owner_of(player.get("player_id")) in owner_by_id
                        else None
                    ),
                }
                for player in lobby.get("players", [])
            ],
        }
        return {
            "ok": True,
            "game_id": runtime.game_id,
            "revision": runtime.revision,
            "participation_mode": runtime.participation_mode.value,
            "lifecycle": runtime.lifecycle.value,
            "room_code": runtime.room_code,
            "room_name": runtime.room_name,
            "advertised_origin": runtime.advertised_origin,
            "self": serialize_participant(access.participant),
            "participants": participants,
            "permissions": {
                "can_configure": is_host and is_lobby,
                "can_add_player": is_host and is_lobby,
                "can_remove_player": is_host and is_lobby,
                "can_assign_profession": is_host and is_lobby,
                "can_assign_seat": is_host and is_lobby and runtime.participation_mode is ParticipationMode.MULTIPLAYER,
                "can_unassign_seat": is_host and is_lobby,
                "can_start_game": can_start_game,
                "can_leave": (not is_host) and is_lobby,
                "can_close": is_host and is_lobby and runtime.participation_mode is ParticipationMode.MULTIPLAYER,
            },
            "start_readiness": start_readiness,
            "lobby": safe_lobby,
        }


def parse_participation_mode(value: Literal["hotseat", "multiplayer"] | str) -> ParticipationMode:
    try:
        return ParticipationMode(str(value).strip().lower())
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Unsupported participation mode.") from exc
