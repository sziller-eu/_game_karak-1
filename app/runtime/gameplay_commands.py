from __future__ import annotations

import os
from collections.abc import Callable
from enum import Enum
from typing import Any, TypeVar

from fastapi import HTTPException

from app.runtime.game_runtime import GameLifecycle, ParticipationMode
from app.runtime.projections import engine_player_id_to_runtime_seat_id
from app.runtime.session import RuntimeAccess, run_runtime_mutation

T = TypeVar("T")


class GameplayAuthority(str, Enum):
    ANY_PARTICIPANT = "any_participant"
    ACTIVE_SEAT_OWNER = "active_seat_owner"
    SPECIFIED_SEAT_OWNER = "specified_seat_owner"
    PENDING_SEAT_OWNER = "pending_seat_owner"
    GAME_HOST = "game_host"
    APPLICATION_ADMIN = "application_admin"
    LOCAL_DEVELOPMENT_ONLY = "local_development_only"
    DEFERRED_SPECIAL_AUTHORITY = "deferred_special_authority"
    PENDING_OWNER = "pending_owner"
    CHALLENGER_OWNER = "challenger_owner"
    FIGHT_ROLE_OWNER = "fight_role_owner"
    WINNER_OWNER = "winner_owner"


def active_runtime_seat_id(access: RuntimeAccess) -> str:
    active_player = access.runtime.graph.get_active_player()
    if active_player is None:
        raise HTTPException(status_code=409, detail="No active player is available.")
    try:
        return engine_player_id_to_runtime_seat_id(active_player.player_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Active player seat cannot be resolved.") from exc


def participant_owns_seat(access: RuntimeAccess, seat_id: str) -> bool:
    return access.runtime.seat_ownership.participant_owns_seat(
        participant_id=access.participant.participant_id,
        player_id=seat_id,
    )


def participant_owns_engine_player(access: RuntimeAccess, player_id: int | str | None) -> bool:
    seat_id = _seat_id_for_engine_player(player_id)
    return participant_owns_seat(access, seat_id)


def require_gameplay_authority(
    access: RuntimeAccess,
    authority: GameplayAuthority,
    *,
    specified_seat_id: str | None = None,
    pending_owner: str | None = None,
    fight_role: str | None = None,
    arena_loot: dict[str, Any] | None = None,
    arena_opponent_id: int | None = None,
) -> None:
    if authority is GameplayAuthority.ANY_PARTICIPANT:
        return

    if authority is GameplayAuthority.GAME_HOST:
        if access.participant.participant_id != access.runtime.host_participant_id:
            raise HTTPException(status_code=403, detail="Game host authority required.")
        return

    if authority is GameplayAuthority.ACTIVE_SEAT_OWNER:
        seat_id = active_runtime_seat_id(access)
        if not participant_owns_seat(access, seat_id):
            raise HTTPException(
                status_code=403,
                detail="This player is controlled by another participant.",
            )
        return

    if authority is GameplayAuthority.SPECIFIED_SEAT_OWNER:
        if not specified_seat_id:
            raise HTTPException(status_code=400, detail="Target player seat is required.")
        if not participant_owns_seat(access, specified_seat_id):
            raise HTTPException(
                status_code=403,
                detail="This player is controlled by another participant.",
            )
        return

    if authority is GameplayAuthority.PENDING_SEAT_OWNER:
        raise HTTPException(
            status_code=403,
            detail="Pending-choice multiplayer authority is not implemented for this command.",
        )

    if authority is GameplayAuthority.PENDING_OWNER:
        _require_pending_owner(access, pending_owner)
        return

    if authority is GameplayAuthority.CHALLENGER_OWNER:
        _require_arena_challenger_owner(access, arena_opponent_id)
        return

    if authority is GameplayAuthority.FIGHT_ROLE_OWNER:
        _require_fight_role_owner(access, fight_role)
        return

    if authority is GameplayAuthority.WINNER_OWNER:
        _require_arena_loot_winner_owner(access, arena_loot)
        return

    if authority is GameplayAuthority.DEFERRED_SPECIAL_AUTHORITY:
        if (
            access.runtime.participation_mode is ParticipationMode.HOTSEAT
            and _participant_owns_all_engine_seats(access)
        ):
            return
        raise HTTPException(
            status_code=403,
            detail="Special multiplayer command authority is not implemented for this command.",
        )

    if authority in {GameplayAuthority.APPLICATION_ADMIN, GameplayAuthority.LOCAL_DEVELOPMENT_ONLY}:
        if _local_development_game_debug_enabled():
            return
        raise HTTPException(status_code=403, detail="Local development debug authority required.")

    raise HTTPException(status_code=403, detail="Gameplay command authority denied.")


def run_gameplay_command(
    *,
    access: RuntimeAccess,
    expected_revision: int,
    command_name: str,
    authority: GameplayAuthority,
    operation: Callable[[], T],
    specified_seat_id: str | None = None,
    pending_owner: str | None = None,
    fight_role: str | None = None,
    arena_loot: dict[str, Any] | None = None,
    arena_opponent_id: int | None = None,
    value_error_status: int = 400,
) -> dict[str, Any]:
    """Run one authoritative gameplay command behind the runtime mutation boundary."""

    try:
        result = run_runtime_mutation(
            runtime=access.runtime,
            command_name=command_name,
            operation=lambda: _authorized_operation(
                access=access,
                authority=authority,
                operation=operation,
                specified_seat_id=specified_seat_id,
                pending_owner=pending_owner,
                fight_role=fight_role,
                arena_loot=arena_loot,
                arena_opponent_id=arena_opponent_id,
            ),
            fault_on_exception=True,
            expected_revision=expected_revision,
            require_expected_revision=True,
            required_lifecycle=GameLifecycle.IN_GAME,
        )
    except ValueError as exc:
        raise HTTPException(status_code=value_error_status, detail=str(exc)) from exc

    response = dict(result) if isinstance(result, dict) else {"result": result}
    response.setdefault("ok", True)
    response["revision"] = access.runtime.revision
    return response


def _authorized_operation(
    *,
    access: RuntimeAccess,
    authority: GameplayAuthority,
    operation: Callable[[], T],
    specified_seat_id: str | None,
    pending_owner: str | None,
    fight_role: str | None,
    arena_loot: dict[str, Any] | None,
    arena_opponent_id: int | None,
) -> T:
    require_gameplay_authority(
        access,
        authority,
        specified_seat_id=specified_seat_id,
        pending_owner=pending_owner,
        fight_role=fight_role,
        arena_loot=arena_loot,
        arena_opponent_id=arena_opponent_id,
    )
    return operation()


def _require_pending_owner(access: RuntimeAccess, pending_owner: str | None) -> None:
    if pending_owner in {"curse", "poison", "healing"}:
        player_id = _pending_choice_owner_player_id(access, pending_owner)
        if not participant_owns_engine_player(access, player_id):
            raise HTTPException(
                status_code=403,
                detail="This pending choice is controlled by another participant.",
            )
        return

    if pending_owner == "ko_reaction":
        turn = access.runtime.graph.turn_state
        if turn is None or turn.mode != "awaiting_ko_reaction_choice":
            raise HTTPException(status_code=409, detail="No pending KO reaction choice.")
        reaction = turn.pending_ko_reaction
        if not isinstance(reaction, dict):
            raise HTTPException(status_code=409, detail="No pending KO reaction choice.")
        player_id = reaction.get("affected_player_id")
        if not participant_owns_engine_player(access, player_id):
            raise HTTPException(
                status_code=403,
                detail="This KO reaction is controlled by another participant.",
            )
        return

    raise HTTPException(status_code=403, detail="Pending-choice authority is not implemented for this command.")


def _pending_choice_owner_player_id(access: RuntimeAccess, pending_owner: str) -> int:
    turn = access.runtime.graph.turn_state
    expected_mode = {
        "curse": "awaiting_curse_choice",
        "poison": "awaiting_poison_choice",
        "healing": "awaiting_heal_choice",
    }[pending_owner]
    if turn is None or turn.mode != expected_mode:
        raise HTTPException(status_code=409, detail=f"No pending {pending_owner} choice.")

    pending = {
        "curse": turn.pending_curse_choice,
        "poison": turn.pending_poison_choice,
        "healing": turn.pending_healing_choice,
    }[pending_owner]
    if not isinstance(pending, dict):
        raise HTTPException(
            status_code=409,
            detail=f"Pending {pending_owner} choice has no authoritative owner.",
        )
    owner_id = _dict_int(pending, "owner_player_id")
    if owner_id is None:
        raise HTTPException(
            status_code=409,
            detail=f"Pending {pending_owner} choice has no authoritative owner.",
        )
    return owner_id


def _require_arena_challenger_owner(access: RuntimeAccess, arena_opponent_id: int | None) -> None:
    turn = access.runtime.graph.turn_state
    if turn is None or turn.mode != "awaiting_arena_target_choice":
        raise HTTPException(status_code=409, detail="No pending Arena opponent choice.")
    pending = turn.pending_arena_pvp
    if not isinstance(pending, dict):
        raise HTTPException(status_code=409, detail="No pending Arena opponent choice.")
    challenger_id = pending.get("triggered_by_player_id")
    if not participant_owns_engine_player(access, challenger_id):
        raise HTTPException(
            status_code=403,
            detail="This Arena challenge is controlled by another participant.",
        )
    if arena_opponent_id is None:
        raise HTTPException(status_code=400, detail="Arena opponent is required.")
    eligible_targets = pending.get("eligible_targets")
    if isinstance(eligible_targets, list):
        eligible_ids = {_dict_int(option, "player_id") for option in eligible_targets}
        if int(arena_opponent_id) not in eligible_ids:
            raise HTTPException(status_code=409, detail="Arena opponent is not an eligible candidate.")


def _require_fight_role_owner(access: RuntimeAccess, fight_role: str | None) -> None:
    if fight_role not in {"initiator", "challenged"}:
        raise HTTPException(status_code=400, detail="Fight role must be initiator or challenged.")
    fight_state = access.runtime.graph.current_fight_state
    if fight_state is None:
        raise HTTPException(status_code=409, detail="No active fight state.")
    if fight_role != fight_state.get_editable_role():
        raise HTTPException(status_code=409, detail="Fight role is not currently editable.")

    participant_ref = (
        fight_state.context.initiator
        if fight_role == "initiator"
        else fight_state.context.challenged
    )
    if participant_ref.participant_kind != "player":
        raise HTTPException(status_code=403, detail="Fight role is not controlled by a player seat.")
    if not participant_owns_engine_player(access, participant_ref.player_id):
        raise HTTPException(
            status_code=403,
            detail="This fight role is controlled by another participant.",
        )


def _require_arena_loot_winner_owner(access: RuntimeAccess, arena_loot: dict[str, Any] | None) -> None:
    turn = access.runtime.graph.turn_state
    if turn is None or turn.mode != "awaiting_arena_loot_choice":
        raise HTTPException(status_code=409, detail="No pending Arena loot choice.")
    pending = turn.pending_arena_loot_choice
    if not isinstance(pending, dict):
        raise HTTPException(status_code=409, detail="No pending Arena loot choice.")
    winner_id = pending.get("winner_player_id")
    if not participant_owns_engine_player(access, winner_id):
        raise HTTPException(
            status_code=403,
            detail="Arena loot is controlled by the winner.",
        )
    _validate_arena_loot_selection(pending, arena_loot or {})


def _validate_arena_loot_selection(pending: dict[str, Any], arena_loot: dict[str, Any]) -> None:
    steal_kind = arena_loot.get("steal_kind")
    if steal_kind == "skip":
        return

    stealable = pending.get("stealable")
    if not isinstance(stealable, dict):
        raise HTTPException(status_code=409, detail="Arena loot options are unavailable.")

    if steal_kind == "treasure_value":
        if stealable.get("treasure") is None:
            raise HTTPException(status_code=409, detail="Arena treasure is not available to steal.")
        return

    if steal_kind == "slot_item":
        source_slot_group = arena_loot.get("source_slot_group")
        source_slot_index = arena_loot.get("source_slot_index")
        for option in stealable.get("slot_items") or []:
            option_index = _dict_int(option, "source_slot_index")
            if (
                option.get("source_slot_group") == source_slot_group
                and option_index is not None
                and source_slot_index is not None
                and option_index == int(source_slot_index)
            ):
                return
        raise HTTPException(status_code=409, detail="Arena loot item is no longer available.")

    raise HTTPException(status_code=400, detail="Unsupported Arena loot selection.")


def _seat_id_for_engine_player(player_id: int | str | None) -> str:
    try:
        return engine_player_id_to_runtime_seat_id(player_id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail="Player seat cannot be resolved.") from exc


def _dict_int(value: dict[str, Any], key: str) -> int | None:
    try:
        raw_value = value.get(key)
    except AttributeError:
        return None
    if raw_value is None:
        return None
    try:
        return int(raw_value)
    except (TypeError, ValueError):
        return None


def _local_development_game_debug_enabled() -> bool:
    return os.environ.get("KARAK_LOCAL_DEV_GAME_DEBUG", "").strip().lower() in {
        "1",
        "true",
        "yes",
        "on",
    }


def _participant_owns_all_engine_seats(access: RuntimeAccess) -> bool:
    players = list(getattr(access.runtime.graph, "players", []) or [])
    if not players:
        return False
    for player in players:
        try:
            seat_id = engine_player_id_to_runtime_seat_id(player.player_id)
        except ValueError:
            return False
        if not participant_owns_seat(access, seat_id):
            return False
    return True
