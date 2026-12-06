from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.dto import MoveRequest
from app.karak_router_bundle import create_karak_service_container
from app.routers.router_game_sessions import CreateGameRequest, JoinGameRequest, build_game_sessions_router
from app.routers.router_phase3_game import build_game_router
from app.runtime import GameLifecycle, ParticipationMode
from app.runtime.gameplay_commands import GameplayAuthority, active_runtime_seat_id, run_gameplay_command
from app.runtime.projections import project_runtime_state, runtime_seat_id_to_engine_player_id
from app.runtime.session import expected_revision_header, resolve_runtime_access


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def create_controlled_multiplayer_in_game():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    create = endpoint(sessions_router, "/api/games")
    join = endpoint(sessions_router, "/api/games/join")

    host_response = create(CreateGameRequest(participation_mode="multiplayer", display_name="Host"))
    guest_response = join(JoinGameRequest(room_code=host_response["room_code"], display_name="Guest"))
    runtime = services.runtime_registry.get(host_response["game_id"])
    host_access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=host_response["participant_token"],
    )
    guest_access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=guest_response["participant_token"],
    )

    runtime.lobby.add_player("Host seat")
    runtime.lobby.add_player("Guest seat")
    players = runtime.lobby.get_state()["players"]
    players[0]["profession"] = runtime.lobby.get_character_catalog()[0]["profession"]
    players[1]["profession"] = runtime.lobby.get_character_catalog()[1]["profession"]
    runtime.assign_seat(player_id=players[0]["player_id"], participant_id=host_access.participant.participant_id)
    runtime.assign_seat(player_id=players[1]["player_id"], participant_id=guest_access.participant.participant_id)
    runtime.graph.setup_players_from_lobby(players)
    runtime.lifecycle = GameLifecycle.IN_GAME
    return services, runtime, host_access, guest_access


def build_phase3_router(services):
    return build_game_router(
        runtime_registry=services.runtime_registry,
        ascii_tiles={},
        item_features={},
        get_entity_by_id=lambda entity_id: {"injury_modes": ["combat"]},
    )


def test_gameplay_command_boundary_requires_expected_revision_and_increments_once():
    _, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    before = runtime.revision

    result = run_gameplay_command(
        access=host_access,
        expected_revision=before,
        command_name="test.command",
        authority=GameplayAuthority.ACTIVE_SEAT_OWNER,
        operation=lambda: {"changed": True},
    )

    assert result["ok"] is True
    assert result["revision"] == before + 1
    assert runtime.revision == before + 1

    with pytest.raises(HTTPException) as missing:
        expected_revision_header(None)
    assert missing.value.status_code == 428


def test_revision_conflict_rejects_without_mutating_or_faulting():
    _, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    before = runtime.revision
    called = False

    def operation():
        nonlocal called
        called = True
        return {"changed": True}

    with pytest.raises(HTTPException) as stale:
        run_gameplay_command(
            access=host_access,
            expected_revision=before - 1,
            command_name="test.command",
            authority=GameplayAuthority.ACTIVE_SEAT_OWNER,
            operation=operation,
        )

    assert stale.value.status_code == 409
    assert stale.value.detail["current_revision"] == before
    assert called is False
    assert runtime.revision == before
    assert runtime.lifecycle is GameLifecycle.IN_GAME


def test_active_seat_owner_can_move_and_non_owner_cannot(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    move = endpoint(router, "/api/games/{game_id}/game/move")
    moved = []

    def fake_move(direction, is_mage=False, **kwargs):
        moved.append(direction)
        return {"moved": direction}

    monkeypatch.setattr(runtime.graph, "move", fake_move)
    before = runtime.revision

    response = move(
        MoveRequest(direction="N"),
        access=host_access,
        expected_revision=before,
    )

    assert response["moved"] == "N"
    assert response["revision"] == before + 1
    assert moved == ["N"]

    with pytest.raises(HTTPException) as denied:
        move(
            MoveRequest(direction="S"),
            access=guest_access,
            expected_revision=runtime.revision,
        )

    assert denied.value.status_code == 403
    assert moved == ["N"]
    assert runtime.revision == before + 1


def test_game_host_without_active_seat_cannot_issue_player_command(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    move = endpoint(router, "/api/games/{game_id}/game/move")
    runtime.unassign_seat("p1")
    runtime.assign_seat(player_id="p1", participant_id=guest_access.participant.participant_id)
    monkeypatch.setattr(runtime.graph, "move", lambda *args, **kwargs: {"moved": True})

    with pytest.raises(HTTPException) as denied:
        move(
            MoveRequest(direction="N"),
            access=host_access,
            expected_revision=runtime.revision,
        )

    assert denied.value.status_code == 403
    assert runtime.revision == 1


def test_end_turn_transfers_projected_authority_to_next_seat_owner(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    end_turn = endpoint(router, "/api/games/{game_id}/game/turn/end")

    def fake_end_turn():
        runtime.graph.active_player_idx = 1
        return {"turn_ended": True}

    monkeypatch.setattr(runtime.graph, "request_end_turn", fake_end_turn)

    response = end_turn(access=host_access, expected_revision=runtime.revision)

    assert response["revision"] == 2
    assert active_runtime_seat_id(guest_access) == "p2"
    assert project_runtime_state(host_access)["permissions"]["can_act"] is False
    assert project_runtime_state(guest_access)["permissions"]["can_act"] is True


def test_cross_game_token_and_target_runtime_are_rejected():
    services_a, runtime_a, host_access_a, _ = create_controlled_multiplayer_in_game()
    services_b, runtime_b, _, _ = create_controlled_multiplayer_in_game()

    with pytest.raises(HTTPException) as cross_game:
        resolve_runtime_access(
            registry=services_b.runtime_registry,
            game_id=runtime_b.game_id,
            participant_token="not-a-token-from-game-b",
        )
    assert cross_game.value.status_code == 403

    assert project_runtime_state(host_access_a)["game_id"] == runtime_a.game_id
    assert project_runtime_state(host_access_a)["game_id"] != runtime_b.game_id


def test_deferred_special_authority_fails_closed_for_multiplayer_but_not_hotseat():
    _, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    before = runtime.revision

    with pytest.raises(HTTPException) as denied:
        run_gameplay_command(
            access=guest_access,
            expected_revision=before,
            command_name="test.deferred",
            authority=GameplayAuthority.DEFERRED_SPECIAL_AUTHORITY,
            operation=lambda: {"resolved": True},
        )

    assert denied.value.status_code == 403
    assert runtime.revision == before

    runtime.participation_mode = ParticipationMode.HOTSEAT
    runtime.unassign_seat("p2")
    runtime.assign_seat(player_id="p2", participant_id=host_access.participant.participant_id)
    response = run_gameplay_command(
        access=host_access,
        expected_revision=before,
        command_name="test.deferred",
        authority=GameplayAuthority.DEFERRED_SPECIAL_AUTHORITY,
        operation=lambda: {"resolved": True},
    )

    assert response["resolved"] is True
    assert response["revision"] == before + 1


def test_host_reset_allowed_but_debug_denied_by_default(monkeypatch):
    services, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    reset = endpoint(router, "/api/games/{game_id}/game/reset")
    repair = endpoint(router, "/api/games/{game_id}/game/debug/repair_players")
    monkeypatch.setattr(runtime.graph, "reset_world", lambda: {"reset": True})
    monkeypatch.setattr(runtime.graph, "repair_players_on_missing_tiles", lambda: {"repaired": True})

    reset_response = reset(access=host_access, expected_revision=runtime.revision)
    assert reset_response["revision"] == 2

    with pytest.raises(HTTPException) as denied:
        repair(access=host_access, expected_revision=runtime.revision)
    assert denied.value.status_code == 403
    assert runtime.revision == 2


def test_seat_id_conversion_rejects_malformed_values():
    assert runtime_seat_id_to_engine_player_id("p12") == 12
    with pytest.raises(ValueError):
        runtime_seat_id_to_engine_player_id("12")
