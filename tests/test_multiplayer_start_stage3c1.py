from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.dto import MoveRequest
from app.karak_router_bundle import create_karak_service_container
from app.routers.router_game_sessions import (
    CreateGameRequest,
    JoinGameRequest,
    build_game_sessions_router,
)
from app.routers.router_phase2_lobby import (
    AddHotseatPlayerRequest,
    AssignProfessionRequest,
    AssignSeatRequest,
    StartGameRequest,
    build_lobby_router,
)
from app.routers.router_phase3_game import build_game_router
from app.runtime import GameLifecycle, ParticipationMode
from app.runtime.game_sessions import calculate_lobby_start_readiness, project_lobby_participation
from app.runtime.projections import project_runtime_state
from app.runtime.session import resolve_runtime_access


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def first_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[0]["profession"]


def second_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[1]["profession"]


def build_phase3_router(services):
    return build_game_router(
        runtime_registry=services.runtime_registry,
        ascii_tiles={},
        item_features={},
        get_entity_by_id=lambda entity_id: {"injury_modes": ["combat"]},
    )


def create_ready_multiplayer_lobby():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    lobby_router = build_lobby_router(services.runtime_registry)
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

    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    assign_profession = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign_seat = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/assign")

    add(AddHotseatPlayerRequest(display_name="Host seat"), access=host_access, expected_revision=runtime.revision)
    host_seat_id = runtime.lobby.get_state()["players"][-1]["player_id"]
    add(AddHotseatPlayerRequest(display_name="Guest seat"), access=host_access, expected_revision=runtime.revision)
    guest_seat_id = runtime.lobby.get_state()["players"][-1]["player_id"]
    assign_profession(
        AssignProfessionRequest(player_id=host_seat_id, profession=first_profession(runtime)),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assign_profession(
        AssignProfessionRequest(player_id=guest_seat_id, profession=second_profession(runtime)),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assign_seat(
        host_seat_id,
        AssignSeatRequest(participant_id=host_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assign_seat(
        guest_seat_id,
        AssignSeatRequest(participant_id=guest_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    return services, runtime, host_response, guest_response, host_access, guest_access


def test_multiplayer_readiness_projection_matches_start_policy():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    create = endpoint(sessions_router, "/api/games")

    host_response = create(CreateGameRequest(participation_mode="multiplayer", display_name="Host"))
    runtime = services.runtime_registry.get(host_response["game_id"])
    host_access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=host_response["participant_token"],
    )

    unready = project_lobby_participation(host_access)
    reason_codes = {reason["code"] for reason in unready["start_readiness"]["blocking_reasons"]}
    assert unready["start_readiness"]["ready"] is False
    assert "too_few_participants" in reason_codes
    assert "too_few_player_seats" in reason_codes
    assert unready["permissions"]["can_start_game"] is False

    _, ready_runtime, _, _, ready_host_access, ready_guest_access = create_ready_multiplayer_lobby()
    host_projection = project_lobby_participation(ready_host_access)
    guest_projection = project_lobby_participation(ready_guest_access)
    assert calculate_lobby_start_readiness(ready_runtime)["ready"] is True
    assert host_projection["start_readiness"]["ready"] is True
    assert host_projection["permissions"]["can_start_game"] is True
    assert guest_projection["permissions"]["can_start_game"] is False


def test_ready_multiplayer_host_start_initializes_game_and_invalidates_room_code():
    services, runtime, host_response, _, host_access, guest_access = create_ready_multiplayer_lobby()
    lobby_router = build_lobby_router(services.runtime_registry)
    sessions_router = build_game_sessions_router(services.runtime_registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    join = endpoint(sessions_router, "/api/games/join")
    old_room_code = host_response["room_code"]
    before_revision = runtime.revision

    response = start(StartGameRequest(runtime_config=None), access=host_access, expected_revision=before_revision)

    assert response["ok"] is True
    assert response["revision"] == before_revision + 1
    assert runtime.lifecycle is GameLifecycle.IN_GAME
    assert runtime.participation_mode is ParticipationMode.MULTIPLAYER
    assert runtime.room_code is None
    assert len(runtime.graph.players) == 2
    assert runtime.revision == before_revision + 1

    with pytest.raises(KeyError):
        services.runtime_registry.resolve_room_code(old_room_code)
    with pytest.raises(HTTPException) as late_join:
        join(JoinGameRequest(room_code=old_room_code, display_name="Late"))
    assert late_join.value.status_code == 404

    host_projection = project_runtime_state(host_access)
    guest_projection = project_runtime_state(guest_access)
    assert host_projection["lifecycle"] == "in_game"
    assert guest_projection["lifecycle"] == "in_game"
    assert host_projection["game_id"] == guest_projection["game_id"] == runtime.game_id
    assert host_projection["self"]["participant_id"] == host_response["participant"]["participant_id"]


def test_start_failures_do_not_mutate_or_increment():
    services, runtime, _, _, host_access, guest_access = create_ready_multiplayer_lobby()
    lobby_router = build_lobby_router(services.runtime_registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    before = runtime.revision

    with pytest.raises(HTTPException) as non_host:
        start(StartGameRequest(runtime_config=None), access=guest_access, expected_revision=before)
    assert non_host.value.status_code == 403
    assert runtime.revision == before
    assert runtime.lifecycle is GameLifecycle.LOBBY

    with pytest.raises(HTTPException) as stale:
        start(StartGameRequest(runtime_config=None), access=host_access, expected_revision=before - 1)
    assert stale.value.status_code == 409
    assert stale.value.detail["current_revision"] == before
    assert runtime.revision == before
    assert runtime.lifecycle is GameLifecycle.LOBBY

    runtime.unassign_seat("p2")
    unready_revision = runtime.revision
    with pytest.raises(HTTPException) as unready:
        start(StartGameRequest(runtime_config=None), access=host_access, expected_revision=unready_revision)
    assert unready.value.status_code == 409
    assert unready.value.detail["current_revision"] == unready_revision
    assert unready.value.detail["start_readiness"]["ready"] is False
    assert runtime.revision == unready_revision
    assert runtime.lifecycle is GameLifecycle.LOBBY
    assert len(runtime.graph.players) == 0


def test_lobby_freezes_after_multiplayer_start():
    services, runtime, _, _, host_access, _ = create_ready_multiplayer_lobby()
    lobby_router = build_lobby_router(services.runtime_registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    assign_profession = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign_seat = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/assign")

    start(StartGameRequest(runtime_config=None), access=host_access, expected_revision=runtime.revision)
    before = runtime.revision

    with pytest.raises(HTTPException) as add_after_start:
        add(AddHotseatPlayerRequest(display_name="Late seat"), access=host_access, expected_revision=runtime.revision)
    assert add_after_start.value.status_code == 409

    with pytest.raises(HTTPException) as profession_after_start:
        assign_profession(
            AssignProfessionRequest(player_id="p1", profession=first_profession(runtime)),
            access=host_access,
            expected_revision=runtime.revision,
        )
    assert profession_after_start.value.status_code == 409

    with pytest.raises(HTTPException) as seat_after_start:
        assign_seat(
            "p1",
            AssignSeatRequest(participant_id=host_access.participant.participant_id),
            access=host_access,
            expected_revision=runtime.revision,
        )
    assert seat_after_start.value.status_code == 409
    assert runtime.revision == before


def test_live_multiplayer_turn_authority_transfers_between_participants(monkeypatch):
    services, runtime, _, _, host_access, guest_access = create_ready_multiplayer_lobby()
    start = endpoint(build_lobby_router(services.runtime_registry), "/api/games/{game_id}/lobby/start_game")
    start(StartGameRequest(runtime_config=None), access=host_access, expected_revision=runtime.revision)
    router = build_phase3_router(services)
    move = endpoint(router, "/api/games/{game_id}/game/move")
    end_turn = endpoint(router, "/api/games/{game_id}/game/turn/end")
    moves = []

    def fake_move(direction, is_mage=False, **kwargs):
        moves.append((runtime.graph.get_active_player().player_id, direction))
        return {"moved": direction}

    def fake_end_turn():
        runtime.graph.active_player_idx = 1
        return {"turn_ended": True}

    monkeypatch.setattr(runtime.graph, "move", fake_move)
    monkeypatch.setattr(runtime.graph, "request_end_turn", fake_end_turn)

    assert project_runtime_state(host_access)["permissions"]["can_act"] is True
    assert project_runtime_state(guest_access)["permissions"]["can_act"] is False

    with pytest.raises(HTTPException) as guest_denied:
        move(MoveRequest(direction="N"), access=guest_access, expected_revision=runtime.revision)
    assert guest_denied.value.status_code == 403
    denied_revision = runtime.revision

    host_move = move(MoveRequest(direction="N"), access=host_access, expected_revision=runtime.revision)
    assert host_move["revision"] == denied_revision + 1
    end_turn(access=host_access, expected_revision=runtime.revision)

    assert project_runtime_state(host_access)["permissions"]["can_act"] is False
    assert project_runtime_state(guest_access)["permissions"]["can_act"] is True

    with pytest.raises(HTTPException) as host_denied:
        move(MoveRequest(direction="S"), access=host_access, expected_revision=runtime.revision)
    assert host_denied.value.status_code == 403

    guest_move = move(MoveRequest(direction="S"), access=guest_access, expected_revision=runtime.revision)
    assert guest_move["revision"] == runtime.revision
    assert moves == [(1, "N"), (2, "S")]


def test_multiplayer_phase2_frontend_uses_readiness_and_lifecycle_routing():
    js = open("app/static/js/phase2_lobby.js", encoding="utf-8").read()

    assert "handleLobbyLifecycle(projection)" in js
    assert 'lifecycle === "in_game"' in js
    assert 'window.location.href = karakPath("/phase3")' in js
    assert "latestLobbyProjection?.start_readiness" in js
    assert "Multiplayer gameplay pending" not in js
    assert "apiJson(lobbyApi(\"/character_catalog\"))" in js
    assert "const projection = await fetchLobbyProjection({ sinceRevision });" in js
