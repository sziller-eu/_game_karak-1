from __future__ import annotations

import copy
import re
from typing import Any

from app.engine.game_engine import DungeonGraph
from app.engine.runtime import TileNode, TurnActor, TurnState
from app.runtime.game_runtime import GameLifecycle, GameRuntime, Participant, ParticipationMode
from app.runtime.session import RuntimeAccess


_RUNTIME_SEAT_RE = re.compile(r"^p([1-9][0-9]*)$")


def engine_player_id_to_runtime_seat_id(player_id: int | str) -> str:
    """Convert a numeric engine player ID into a runtime/lobby seat ID."""

    try:
        numeric_id = int(player_id)
    except (TypeError, ValueError) as exc:
        raise ValueError("Engine player ID must be numeric.") from exc
    if numeric_id <= 0:
        raise ValueError("Engine player ID must be positive.")
    return f"p{numeric_id}"


def runtime_seat_id_to_engine_player_id(player_id: str) -> int:
    """Convert a runtime/lobby seat ID such as ``p1`` into an engine player ID."""

    match = _RUNTIME_SEAT_RE.fullmatch(str(player_id or "").strip())
    if not match:
        raise ValueError("Runtime seat ID must use the p<number> format.")
    return int(match.group(1))


def project_runtime_state(access: RuntimeAccess, *, since_revision: int | None = None) -> dict | None:
    """Project the current runtime lifecycle state for one resolved participant.

    Returns ``None`` when the caller already has the current revision.
    """

    runtime = access.runtime
    with runtime.lock:
        current_revision = runtime.revision
        if since_revision is not None and since_revision == current_revision:
            return None

        if runtime.lifecycle is GameLifecycle.IN_GAME:
            return _project_gameplay_state_locked(runtime, access.participant, current_revision)
        if runtime.lifecycle is GameLifecycle.FAULTED:
            return _project_faulted_state_locked(runtime, access.participant, current_revision)
        if runtime.lifecycle is GameLifecycle.CLOSED:
            return _project_closed_state_locked(runtime, access.participant, current_revision)
        if runtime.lifecycle is GameLifecycle.RESULTS:
            return _project_result_signal_state_locked(runtime, access.participant, current_revision)

    from app.runtime.game_sessions import project_lobby_participation

    return project_lobby_participation(access)


def _project_gameplay_state_locked(
    runtime: GameRuntime,
    participant: Participant,
    revision: int,
) -> dict:
    graph = runtime.graph
    participants = _project_participants(runtime)
    active_player = graph.get_active_player()
    active_player_id = active_player.player_id if active_player is not None else None
    pending_owner_seat_id = _pending_owner_seat_id(graph, runtime)

    return {
        "ok": True,
        "game_id": runtime.game_id,
        "revision": revision,
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "room_code": runtime.room_code,
        "self": participant.to_safe_dict(),
        "participants": participants,
        "permissions": _project_gameplay_permissions(
            runtime=runtime,
            participant=participant,
            active_player_id=active_player_id,
            pending_owner_seat_id=pending_owner_seat_id,
        ),
        "game": {
            "map": _project_map_state(graph),
            "players": _project_players(graph, runtime, participant),
            "active_player_idx": graph.active_player_idx,
            "active_player": (
                _project_player(graph, runtime, participant, active_player)
                if active_player is not None
                else None
            ),
            "active_actor": _project_active_actor(graph),
            "turn_actors": _project_turn_actors(graph),
            "game_masters": _detach(graph.serialize_game_masters()),
            "turn": _project_turn_state(graph, runtime, participant),
            "inventory": _project_inventory_state(graph),
            "fight": _project_fight_state(graph),
            "pending": _project_pending_state(graph, runtime, participant),
            "result_signal": _project_result_signal(graph),
        },
    }


def _project_faulted_state_locked(runtime: GameRuntime, participant: Participant, revision: int) -> dict:
    return {
        "ok": True,
        "game_id": runtime.game_id,
        "revision": revision,
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "self": participant.to_safe_dict(),
        "participants": _project_participants(runtime),
        "fault_info": runtime.fault_info.to_safe_dict() if runtime.fault_info else None,
    }


def _project_closed_state_locked(runtime: GameRuntime, participant: Participant, revision: int) -> dict:
    return {
        "ok": True,
        "game_id": runtime.game_id,
        "revision": revision,
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "self": participant.to_safe_dict(),
        "participants": _project_participants(runtime),
        "closed": True,
    }


def _project_result_signal_state_locked(runtime: GameRuntime, participant: Participant, revision: int) -> dict:
    return {
        "ok": True,
        "game_id": runtime.game_id,
        "revision": revision,
        "participation_mode": runtime.participation_mode.value,
        "lifecycle": runtime.lifecycle.value,
        "self": participant.to_safe_dict(),
        "participants": _project_participants(runtime),
        "result_signal": _project_result_signal(runtime.graph),
    }


def _project_participants(runtime: GameRuntime) -> list[dict]:
    return [
        participant.to_safe_dict()
        for participant in sorted(
            runtime.participants.values(),
            key=lambda item: (not item.is_host, item.display_name.casefold(), item.participant_id),
        )
    ]


def _project_gameplay_permissions(
    *,
    runtime: GameRuntime,
    participant: Participant,
    active_player_id: int | None,
    pending_owner_seat_id: str | None,
) -> dict:
    active_seat_id = None
    active_owned_seat_id = None
    if active_player_id is not None:
        active_seat_id = engine_player_id_to_runtime_seat_id(active_player_id)
        if runtime.seat_ownership.participant_owns_seat(
            participant_id=participant.participant_id,
            player_id=active_seat_id,
        ):
            active_owned_seat_id = active_seat_id

    pending_owned_seat_id = (
        pending_owner_seat_id
        if pending_owner_seat_id is not None
        and runtime.seat_ownership.participant_owns_seat(
            participant_id=participant.participant_id,
            player_id=pending_owner_seat_id,
        )
        else None
    )
    can_act = active_owned_seat_id is not None
    can_resolve_pending_choice = pending_owned_seat_id is not None
    can_resolve_ko_reaction = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="ko_reaction",
    )
    can_choose_arena_opponent = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="arena_pvp",
    )
    can_choose_arena_loot = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="arena_loot_choice",
    )
    can_resolve_curse_choice = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="curse",
    )
    can_resolve_poison_choice = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="poison",
    )
    can_resolve_healing_choice = _participant_owns_pending(
        runtime=runtime,
        participant=participant,
        graph=runtime.graph,
        pending_kind="healing",
    )
    fight_owned_role = _fight_owned_role(runtime=runtime, participant=participant)
    can_edit_fight = fight_owned_role is not None
    can_resolve_pending_choice = (
        can_resolve_pending_choice
        or can_resolve_curse_choice
        or can_resolve_poison_choice
        or can_resolve_healing_choice
        or can_resolve_ko_reaction
        or can_choose_arena_opponent
        or can_choose_arena_loot
    )
    return {
        "can_act": can_act,
        "active_player_id": active_player_id,
        "active_player_seat_id": active_seat_id,
        "active_owned_player_id": active_owned_seat_id,
        "pending_owned_player_id": pending_owned_seat_id,
        "can_end_turn": can_act,
        "can_use_inventory": can_act,
        "can_resolve_pending_choice": can_resolve_pending_choice,
        "can_resolve_curse_choice": can_resolve_curse_choice,
        "can_resolve_poison_choice": can_resolve_poison_choice,
        "can_resolve_healing_choice": can_resolve_healing_choice,
        "can_resolve_ko_reaction": can_resolve_ko_reaction,
        "can_choose_arena_opponent": can_choose_arena_opponent,
        "can_choose_arena_loot": can_choose_arena_loot,
        "can_edit_fight": can_edit_fight,
        "fight_owned_role": fight_owned_role,
        "can_reset": participant.participant_id == runtime.host_participant_id,
        "can_view_debug": False,
    }


def _project_map_state(graph: DungeonGraph) -> dict:
    tiles = {
        f"{x},{y}": _project_tile(tile)
        for (x, y), tile in sorted(graph.tiles.items())
    }
    for (x, y), tile in sorted(graph.pending_tiles.items()):
        tiles[f"{x},{y}"] = _project_tile(tile)

    active = graph.get_active_player()
    player_position = (
        {"x": active.x, "y": active.y}
        if active is not None
        else {"x": graph.player_x, "y": graph.player_y}
    )
    return {
        "tiles": tiles,
        "player": player_position,
        "tiles_left": len(graph.tile_pool),
        "entities_left": len(graph.entity_pool),
        "game_scope": graph.game_scope,
        "game_over": graph.game_over,
        "game_result": _detach(graph.game_result),
        "game_phase": graph.game_phase,
        "escape_trigger": _detach(graph.escape_trigger),
        "world_event": _detach(graph.world_event_state.to_dict()),
        "kill_stats": _detach(graph.serialize_kill_stats()),
        "room_x_discovered": graph.room_x_discovered,
        "room_x_karak_limit": int(graph.rules_general.get("room_x_karak_limit", 5)),
        "karak_triggered": graph.karak_triggered,
        "last_karak_event": _detach(graph.last_karak_event),
        "last_room_x_event": _detach(graph.last_room_x_event),
    }


def _project_tile(tile: TileNode) -> dict:
    row = _detach(tile.to_dict())
    row["doors"] = dict(tile.doors)
    return row


def _project_players(graph: DungeonGraph, runtime: GameRuntime, participant: Participant) -> list[dict]:
    return [
        _project_player(graph, runtime, participant, player)
        for player in graph.players
    ]


def _project_player(
    graph: DungeonGraph,
    runtime: GameRuntime,
    participant: Participant,
    player: Any,
) -> dict:
    row = _detach(player.to_dict())
    player_seat_id = engine_player_id_to_runtime_seat_id(player.player_id)
    row["runtime_player_id"] = player_seat_id
    row["owner_participant_id"] = runtime.seat_ownership.owner_of(player_seat_id)
    row["pvp_stats"] = _detach(graph.get_pvp_stats_for_player(player.player_id))
    position = (player.x, player.y)
    row["position_state"] = {
        "is_on_committed_tile": position in graph.tiles,
        "is_on_pending_tile": position in graph.pending_tiles,
        "has_any_tile": position in graph.tiles or position in graph.pending_tiles,
    }
    row["skills_ui"] = _detach(graph.build_skill_ui_for_player(player))
    row["scout_pocket"] = _filter_scout_pocket(
        row.get("scout_pocket"),
        runtime=runtime,
        participant=participant,
        player_seat_id=player_seat_id,
    )
    return row


def _filter_scout_pocket(
    scout_pocket: dict | None,
    *,
    runtime: GameRuntime,
    participant: Participant,
    player_seat_id: str,
) -> dict:
    pocket = _detach(scout_pocket or {})
    if runtime.seat_ownership.participant_owns_seat(
        participant_id=participant.participant_id,
        player_id=player_seat_id,
    ):
        return pocket
    return {
        "count": pocket.get("count", 0),
        "capacity": pocket.get("capacity", 3),
        "redacted": True,
        "tiles": [],
    }


def _project_active_actor(graph: DungeonGraph) -> dict | None:
    active = graph.get_active_player()
    if active is None:
        return None
    return {
        "kind": "player",
        "player_id": active.player_id,
        "actor_id": None,
        "display_name": active.display_name or f"Player #{active.player_id}",
    }


def _project_turn_actors(graph: DungeonGraph) -> list[dict]:
    return [_project_turn_actor(graph, actor) for actor in graph.turn_actors]


def _project_turn_actor(graph: DungeonGraph, actor: TurnActor) -> dict:
    row = _detach(actor.to_dict())
    if actor.kind == "player":
        player = graph.get_player_by_id(actor.player_id)
        active = graph.get_active_player()
        row["display_name"] = (
            player.display_name if player and player.display_name else f"Player #{actor.player_id}"
        )
        row["active"] = bool(active is not None and player is not None and active.player_id == player.player_id)
        return row
    if actor.kind == "game_master":
        gm = graph.game_masters.get(actor.actor_id or "")
        row["display_name"] = gm.display_name if gm else actor.actor_id
        row["active"] = bool(gm.active) if gm else False
        row["game_master"] = _detach(gm.to_dict()) if gm else None
        return row
    row["display_name"] = "Unknown actor"
    row["active"] = False
    return row


def _project_turn_state(graph: DungeonGraph, runtime: GameRuntime, participant: Participant) -> dict | None:
    turn = graph.turn_state
    if turn is None:
        return None
    row = {
        "owner_player_id": turn.owner_player_id,
        "turn_nr": turn.turn_nr,
        "actions_total": turn.actions_total,
        "actions_left": turn.actions_left,
        "mode": turn.mode,
        "action_setup_locked": turn.action_setup_locked,
        "sprint_active_this_turn": turn.sprint_active_this_turn,
        "pending_turn_end_cause": turn.pending_turn_end_cause,
        "pending_forced_fight": turn.pending_forced_fight,
        "pending_item_pickup": turn.pending_item_pickup,
        "pending_retreat": turn.pending_retreat,
        "pending_curse_choice": _project_pending_detail(
            pending_type="curse",
            value=turn.pending_curse_choice,
            owner_engine_player_id=_pending_record_owner(turn.pending_curse_choice),
            runtime=runtime,
            participant=participant,
        ),
        "pending_poison_choice": _project_pending_detail(
            pending_type="poison",
            value=turn.pending_poison_choice,
            owner_engine_player_id=_pending_record_owner(turn.pending_poison_choice),
            runtime=runtime,
            participant=participant,
        ),
        "pending_healing_choice": _project_pending_detail(
            pending_type="healing",
            value=turn.pending_healing_choice,
            owner_engine_player_id=_pending_record_owner(turn.pending_healing_choice),
            runtime=runtime,
            participant=participant,
        ),
        "pending_ko_reaction": _project_pending_detail(
            pending_type="ko_reaction",
            value=turn.pending_ko_reaction,
            owner_engine_player_id=_dict_int(turn.pending_ko_reaction, "affected_player_id") or turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "pending_discovery": _project_pending_detail(
            pending_type="discovery",
            value=turn.pending_discovery,
            owner_engine_player_id=turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "pending_entity_choice": _project_pending_detail(
            pending_type="entity_choice",
            value=turn.pending_entity_choice,
            owner_engine_player_id=turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "pending_entity_encounter": _project_pending_detail(
            pending_type="entity_encounter",
            value=turn.pending_entity_encounter,
            owner_engine_player_id=turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "pending_arena_pvp": _project_pending_detail(
            pending_type="arena_pvp",
            value=turn.pending_arena_pvp,
            owner_engine_player_id=_dict_int(turn.pending_arena_pvp, "triggered_by_player_id") or turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "pending_arena_loot_choice": _project_pending_detail(
            pending_type="arena_loot_choice",
            value=turn.pending_arena_loot_choice,
            owner_engine_player_id=_dict_int(turn.pending_arena_loot_choice, "winner_player_id")
            or _dict_int(turn.pending_arena_loot_choice, "active_player_id")
            or turn.owner_player_id,
            runtime=runtime,
            participant=participant,
        ),
        "item_use_locked_by_combat": turn.item_use_locked_by_combat,
        "last_valid_safe_tile": _coord_tuple(turn.last_valid_safe_tile),
        "ground_snapshot_item_id": turn.ground_snapshot_item_id,
        "item_pickup_origin": turn.item_pickup_origin,
        "used_skill_ids": sorted(turn.used_skill_ids),
        "selected_skill_ids": sorted(turn.selected_skill_ids),
        "skill_values": dict(turn.skill_values),
        "discovered_tile_coords_this_turn": [
            {"x": x, "y": y}
            for x, y in sorted(turn.discovered_tile_coords_this_turn)
        ],
        "fight_continue_after_item_pickup": turn.fight_continue_after_item_pickup,
        "fight_continue_skill_id": turn.fight_continue_skill_id,
    }
    return _detach(row)


def _project_pending_state(graph: DungeonGraph, runtime: GameRuntime, participant: Participant) -> dict:
    turn = graph.turn_state
    if turn is None:
        return {}
    return {
        "owner_player_id": _pending_owner_engine_player_id(turn),
        "owner_player_seat_id": _pending_owner_seat_id(graph, runtime),
        "mode": turn.mode,
        "has_private_pending_choice": _has_private_pending_choice(turn),
        "details": {
            "curse": _project_pending_detail(
                pending_type="curse",
                value=turn.pending_curse_choice,
                owner_engine_player_id=_pending_record_owner(turn.pending_curse_choice),
                runtime=runtime,
                participant=participant,
            ),
            "poison": _project_pending_detail(
                pending_type="poison",
                value=turn.pending_poison_choice,
                owner_engine_player_id=_pending_record_owner(turn.pending_poison_choice),
                runtime=runtime,
                participant=participant,
            ),
            "healing": _project_pending_detail(
                pending_type="healing",
                value=turn.pending_healing_choice,
                owner_engine_player_id=_pending_record_owner(turn.pending_healing_choice),
                runtime=runtime,
                participant=participant,
            ),
            "ko_reaction": _project_pending_detail(
                pending_type="ko_reaction",
                value=turn.pending_ko_reaction,
                owner_engine_player_id=_dict_int(turn.pending_ko_reaction, "affected_player_id") or turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
            "discovery": _project_pending_detail(
                pending_type="discovery",
                value=turn.pending_discovery,
                owner_engine_player_id=turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
            "entity_choice": _project_pending_detail(
                pending_type="entity_choice",
                value=turn.pending_entity_choice,
                owner_engine_player_id=turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
            "entity_encounter": _project_pending_detail(
                pending_type="entity_encounter",
                value=turn.pending_entity_encounter,
                owner_engine_player_id=turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
            "arena_pvp": _project_pending_detail(
                pending_type="arena_pvp",
                value=turn.pending_arena_pvp,
                owner_engine_player_id=_dict_int(turn.pending_arena_pvp, "triggered_by_player_id") or turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
            "arena_loot_choice": _project_pending_detail(
                pending_type="arena_loot_choice",
                value=turn.pending_arena_loot_choice,
                owner_engine_player_id=_dict_int(turn.pending_arena_loot_choice, "winner_player_id")
                or _dict_int(turn.pending_arena_loot_choice, "active_player_id")
                or turn.owner_player_id,
                runtime=runtime,
                participant=participant,
            ),
        },
    }


def _project_pending_detail(
    *,
    pending_type: str,
    value: Any,
    owner_engine_player_id: int | None,
    runtime: GameRuntime,
    participant: Participant,
) -> Any:
    if not value:
        return value
    owner_seat_id = (
        engine_player_id_to_runtime_seat_id(owner_engine_player_id)
        if owner_engine_player_id is not None
        else None
    )
    owner_participant_id = runtime.seat_ownership.owner_of(owner_seat_id) if owner_seat_id else None
    is_owner = owner_participant_id == participant.participant_id
    if is_owner or runtime.participation_mode is ParticipationMode.HOTSEAT:
        return _detach(value)
    return {
        "redacted": True,
        "pending_type": pending_type,
        "owner_player_id": owner_engine_player_id,
        "owner_player_seat_id": owner_seat_id,
    }


def _project_inventory_state(graph: DungeonGraph) -> dict:
    if graph.turn_state is None or graph.get_active_player() is None:
        return {"available": False, "reason": "no_active_turn"}
    try:
        return _detach(graph.get_active_player_inventory_ui())
    except ValueError as exc:
        return {"available": False, "reason": str(exc)}


def _project_fight_state(graph: DungeonGraph) -> dict | None:
    if graph.current_fight_state is None:
        return None
    return _detach(graph.current_fight_state.to_dict())


def _project_result_signal(graph: DungeonGraph) -> dict | None:
    if not graph.game_over and graph.game_scope != "results":
        return None
    return {
        "game_scope": graph.game_scope,
        "game_over": graph.game_over,
        "game_result": _detach(graph.game_result),
        "escape_trigger": _detach(graph.escape_trigger),
    }


def _pending_owner_seat_id(graph: DungeonGraph, runtime: GameRuntime) -> str | None:
    turn = graph.turn_state
    owner_id = _pending_owner_engine_player_id(turn)
    if owner_id is None:
        return None
    seat_id = engine_player_id_to_runtime_seat_id(owner_id)
    return seat_id if runtime.seat_ownership.owner_of(seat_id) is not None else None


def _pending_owner_engine_player_id(turn: TurnState | None) -> int | None:
    if turn is None or not _has_private_pending_choice(turn):
        return None
    if turn.pending_ko_reaction:
        return _dict_int(turn.pending_ko_reaction, "affected_player_id") or turn.owner_player_id
    if turn.pending_curse_choice:
        return _pending_record_owner(turn.pending_curse_choice)
    if turn.pending_poison_choice:
        return _pending_record_owner(turn.pending_poison_choice)
    if turn.pending_healing_choice:
        return _pending_record_owner(turn.pending_healing_choice)
    if turn.pending_arena_pvp:
        return _dict_int(turn.pending_arena_pvp, "triggered_by_player_id") or turn.owner_player_id
    if turn.pending_arena_loot_choice:
        return (
            _dict_int(turn.pending_arena_loot_choice, "winner_player_id")
            or _dict_int(turn.pending_arena_loot_choice, "active_player_id")
            or turn.owner_player_id
        )
    return turn.owner_player_id


def _participant_owns_pending(
    *,
    runtime: GameRuntime,
    participant: Participant,
    graph: DungeonGraph,
    pending_kind: str,
) -> bool:
    turn = graph.turn_state
    if turn is None:
        return False
    owner_id: int | None = None
    if pending_kind == "ko_reaction" and turn.pending_ko_reaction:
        owner_id = _dict_int(turn.pending_ko_reaction, "affected_player_id")
    elif pending_kind == "curse" and turn.pending_curse_choice:
        owner_id = _pending_record_owner(turn.pending_curse_choice)
    elif pending_kind == "poison" and turn.pending_poison_choice:
        owner_id = _pending_record_owner(turn.pending_poison_choice)
    elif pending_kind == "healing" and turn.pending_healing_choice:
        owner_id = _pending_record_owner(turn.pending_healing_choice)
    elif pending_kind == "arena_pvp" and turn.pending_arena_pvp:
        owner_id = _dict_int(turn.pending_arena_pvp, "triggered_by_player_id")
    elif pending_kind == "arena_loot_choice" and turn.pending_arena_loot_choice:
        owner_id = _dict_int(turn.pending_arena_loot_choice, "winner_player_id")
    if owner_id is None:
        return False
    seat_id = engine_player_id_to_runtime_seat_id(owner_id)
    return runtime.seat_ownership.participant_owns_seat(
        participant_id=participant.participant_id,
        player_id=seat_id,
    )


def _fight_owned_role(*, runtime: GameRuntime, participant: Participant) -> str | None:
    fight_state = runtime.graph.current_fight_state
    if fight_state is None:
        return None
    editable_role = fight_state.get_editable_role()
    if editable_role not in {"initiator", "challenged"}:
        return None
    ref = (
        fight_state.context.initiator
        if editable_role == "initiator"
        else fight_state.context.challenged
    )
    if ref.participant_kind != "player" or ref.player_id is None:
        return None
    seat_id = engine_player_id_to_runtime_seat_id(ref.player_id)
    if runtime.seat_ownership.participant_owns_seat(
        participant_id=participant.participant_id,
        player_id=seat_id,
    ):
        return editable_role
    return None


def _has_private_pending_choice(turn: TurnState) -> bool:
    return bool(
        turn.pending_curse_choice
        or turn.pending_poison_choice
        or turn.pending_healing_choice
        or turn.pending_ko_reaction
        or turn.pending_discovery
        or turn.pending_entity_choice
        or turn.pending_entity_encounter
        or turn.pending_arena_pvp
        or turn.pending_arena_loot_choice
    )


def _pending_record_owner(value: Any) -> int | None:
    if not isinstance(value, dict):
        return None
    return _dict_int(value, "owner_player_id")


def _dict_int(value: dict | None, key: str) -> int | None:
    if not isinstance(value, dict) or value.get(key) is None:
        return None
    try:
        return int(value[key])
    except (TypeError, ValueError):
        return None


def _coord_tuple(value: tuple[int, int] | None) -> dict | None:
    if value is None:
        return None
    return {"x": value[0], "y": value[1]}


def _detach(value: Any) -> Any:
    return copy.deepcopy(value)
