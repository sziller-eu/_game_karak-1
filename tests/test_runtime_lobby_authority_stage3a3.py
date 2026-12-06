from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.routers.router_game_sessions import (
    CreateGameRequest,
    JoinGameRequest,
    build_game_sessions_router,
)
from app.routers.router_phase2_lobby import (
    AddHotseatPlayerRequest,
    AssignProfessionRequest,
    AssignSeatRequest,
    SetRuntimeConfigRequest,
    StartGameRequest,
    build_lobby_router,
)
from app.runtime import GameLifecycle, ParticipationMode, create_hotseat_runtime
from app.runtime.game_sessions import project_lobby_participation
from app.runtime.session import resolve_runtime_access
from app.karak_router_bundle import create_karak_service_container


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def create_multiplayer_context():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    create = endpoint(sessions_router, "/api/games")
    create_response = create(CreateGameRequest(participation_mode="multiplayer", display_name="Host"))
    runtime = services.runtime_registry.get(create_response["game_id"])
    host_access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=create_response["participant_token"],
    )
    return services, runtime, create_response, host_access


def join_participant(services, runtime, display_name="Guest"):
    sessions_router = build_game_sessions_router(services.runtime_registry)
    join = endpoint(sessions_router, "/api/games/join")
    response = join(JoinGameRequest(room_code=runtime.room_code, display_name=display_name))
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=response["participant_token"],
    )
    return response, access


def add_seat(services, runtime, access, name="Seat"):
    lobby_router = build_lobby_router(services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/players")
    response = add(
        AddHotseatPlayerRequest(display_name=name),
        access=access,
        expected_revision=runtime.revision,
    )
    return response["lobby_state"]["players"][-1]["player_id"]


def first_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[0]["profession"]


def test_multiplayer_host_authority_and_ordinary_denials_do_not_increment():
    services, runtime, _, host_access = create_multiplayer_context()
    _, guest_access = join_participant(services, runtime)
    lobby_router = build_lobby_router(services.runtime_registry)
    set_config = endpoint(lobby_router, "/api/games/{game_id}/lobby/set_runtime_config")
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/players")

    config = runtime.lobby.get_runtime_config()
    config["GENERAL"]["authority_marker"] = "host"
    set_config(SetRuntimeConfigRequest(runtime_config=config), access=host_access, expected_revision=runtime.revision)
    assert runtime.revision == 2

    before = runtime.revision
    with pytest.raises(HTTPException) as denied_config:
        set_config(SetRuntimeConfigRequest(runtime_config=config), access=guest_access, expected_revision=runtime.revision)
    assert denied_config.value.status_code == 403
    assert runtime.revision == before
    assert runtime.lifecycle is GameLifecycle.LOBBY

    player_id = add_seat(services, runtime, host_access, "Aderyn")
    assert runtime.seat_ownership.owner_of(player_id) is None

    before = runtime.revision
    with pytest.raises(HTTPException) as denied_add:
        add(AddHotseatPlayerRequest(display_name="Denied"), access=guest_access, expected_revision=runtime.revision)
    assert denied_add.value.status_code == 403
    assert runtime.revision == before


def test_host_can_remove_seat_and_assign_profession_ordinary_cannot():
    services, runtime, _, host_access = create_multiplayer_context()
    _, guest_access = join_participant(services, runtime)
    player_id = add_seat(services, runtime, host_access, "Aderyn")
    lobby_router = build_lobby_router(services.runtime_registry)
    assign_profession = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    remove = endpoint(lobby_router, "/api/games/{game_id}/lobby/remove_player/{player_id}")

    assign_profession(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assert runtime.revision == 3

    before = runtime.revision
    with pytest.raises(HTTPException) as denied_profession:
        assign_profession(
            AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
            access=guest_access,
            expected_revision=runtime.revision,
        )
    assert denied_profession.value.status_code == 403
    assert runtime.revision == before

    before = runtime.revision
    with pytest.raises(HTTPException) as denied_remove:
        remove(player_id, access=guest_access, expected_revision=runtime.revision)
    assert denied_remove.value.status_code == 403
    assert runtime.revision == before

    remove(player_id, access=host_access, expected_revision=runtime.revision)
    assert runtime.seat_ownership.owner_of(player_id) is None
    assert runtime.lobby.get_state()["players"] == []


def test_seat_assignment_policy_projection_and_cross_game_validation():
    services, runtime, _, host_access = create_multiplayer_context()
    guest_response, guest_access = join_participant(services, runtime)
    other_services, other_runtime, _, other_host_access = create_multiplayer_context()
    other_guest_response, _ = join_participant(other_services, other_runtime, "Other Guest")
    player_id = add_seat(services, runtime, host_access, "Aderyn")
    second_player_id = add_seat(services, runtime, host_access, "Bryn")
    lobby_router = build_lobby_router(services.runtime_registry)
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/assign")
    unassign = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/unassign")

    before = runtime.revision
    assign(
        player_id,
        AssignSeatRequest(participant_id=guest_response["participant"]["participant_id"]),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assert runtime.revision == before + 1
    assert runtime.seat_ownership.owner_of(player_id) == guest_access.participant.participant_id

    projection = project_lobby_participation(guest_access)
    projected_player = next(p for p in projection["lobby"]["players"] if p["player_id"] == player_id)
    assert projected_player["owner_participant_id"] == guest_access.participant.participant_id
    assert projected_player["owner_display_name"] == "Guest"
    assert projection["self"]["owned_player_ids"] == [player_id]
    assert guest_response["participant_token"] not in repr(projection)
    assert "credential_digest" not in repr(projection)

    with pytest.raises(HTTPException) as transfer:
        assign(
            player_id,
            AssignSeatRequest(participant_id=host_access.participant.participant_id),
            access=host_access,
            expected_revision=runtime.revision,
        )
    assert transfer.value.status_code == 409

    with pytest.raises(HTTPException) as cross_game:
        assign(
            second_player_id,
            AssignSeatRequest(participant_id=other_guest_response["participant"]["participant_id"]),
            access=host_access,
            expected_revision=runtime.revision,
        )
    assert cross_game.value.status_code == 400

    with pytest.raises(HTTPException) as wrong_token:
        assign(
            second_player_id,
            AssignSeatRequest(participant_id=host_access.participant.participant_id),
            access=other_host_access,
            expected_revision=other_runtime.revision,
        )
    assert wrong_token.value.status_code == 400
    assert runtime.revision == before + 1

    assign(
        second_player_id,
        AssignSeatRequest(participant_id=guest_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assert set(runtime.seat_ownership.seats_owned_by(guest_access.participant.participant_id)) == {
        player_id,
        second_player_id,
    }

    unassign(player_id, access=host_access, expected_revision=runtime.revision)
    assert runtime.seat_ownership.owner_of(player_id) is None
    assert guest_access.participant.participant_id in runtime.participants
    assert any(p["player_id"] == player_id for p in runtime.lobby.get_state()["players"])


def test_unassign_rejections_and_player_removal_clear_only_ownership():
    services, runtime, _, host_access = create_multiplayer_context()
    _, guest_access = join_participant(services, runtime)
    player_id = add_seat(services, runtime, host_access, "Aderyn")
    lobby_router = build_lobby_router(services.runtime_registry)
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/assign")
    unassign = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/unassign")
    remove = endpoint(lobby_router, "/api/games/{game_id}/lobby/remove_player/{player_id}")
    assign_profession = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")

    with pytest.raises(HTTPException) as already_unassigned:
        unassign(player_id, access=host_access, expected_revision=runtime.revision)
    assert already_unassigned.value.status_code == 409
    assert runtime.revision == 2

    assign(
        player_id,
        AssignSeatRequest(participant_id=guest_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    assign_profession(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
        access=host_access,
        expected_revision=runtime.revision,
    )
    profession = runtime.lobby.get_state()["players"][0]["profession"]

    before = runtime.revision
    with pytest.raises(HTTPException) as non_host:
        unassign(player_id, access=guest_access, expected_revision=runtime.revision)
    assert non_host.value.status_code == 403
    assert runtime.revision == before

    unassign(player_id, access=host_access, expected_revision=runtime.revision)
    player = runtime.lobby.get_state()["players"][0]
    assert player["player_id"] == player_id
    assert player["profession"] == profession
    assert guest_access.participant.participant_id in runtime.participants

    assign(
        player_id,
        AssignSeatRequest(participant_id=guest_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    remove(player_id, access=host_access, expected_revision=runtime.revision)
    assert runtime.seat_ownership.owner_of(player_id) is None
    assert runtime.lobby.get_state()["players"] == []


def test_participant_leave_invalidates_credential_and_leaves_seats_unassigned():
    services, runtime, _, host_access = create_multiplayer_context()
    guest_response, guest_access = join_participant(services, runtime)
    player_id = add_seat(services, runtime, host_access, "Aderyn")
    lobby_router = build_lobby_router(services.runtime_registry)
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/seats/{player_id}/assign")
    assign(
        player_id,
        AssignSeatRequest(participant_id=guest_access.participant.participant_id),
        access=host_access,
        expected_revision=runtime.revision,
    )
    sessions_router = build_game_sessions_router(services.runtime_registry)
    leave = endpoint(sessions_router, "/api/games/{game_id}/leave")

    before = runtime.revision
    response = leave(access=guest_access, expected_revision=runtime.revision)
    assert response["revision"] == before + 1
    assert guest_access.participant.participant_id not in runtime.participants
    assert runtime.seat_ownership.owner_of(player_id) is None
    assert any(p["player_id"] == player_id for p in runtime.lobby.get_state()["players"])
    assert runtime.resolve_credential(guest_response["participant_token"]) is None

    with pytest.raises(HTTPException) as old_token:
        resolve_runtime_access(
            registry=services.runtime_registry,
            game_id=runtime.game_id,
            participant_token=guest_response["participant_token"],
        )
    assert old_token.value.status_code == 403

    with pytest.raises(HTTPException) as host_leave:
        leave(access=host_access, expected_revision=runtime.revision)
    assert host_leave.value.status_code == 409


def test_leave_after_gameplay_and_cross_game_leave_do_not_affect_other_runtime():
    services, runtime_a, _, host_access_a = create_multiplayer_context()
    guest_response_a, guest_access_a = join_participant(services, runtime_a)
    _, runtime_b, _, _ = create_multiplayer_context()

    runtime_a.lifecycle = GameLifecycle.IN_GAME
    sessions_router = build_game_sessions_router(services.runtime_registry)
    leave = endpoint(sessions_router, "/api/games/{game_id}/leave")

    before_a = runtime_a.revision
    with pytest.raises(HTTPException) as in_game:
        leave(access=guest_access_a, expected_revision=runtime_a.revision)
    assert in_game.value.status_code == 409
    assert runtime_a.revision == before_a
    assert runtime_b.lifecycle is GameLifecycle.LOBBY
    assert runtime_a.resolve_credential(guest_response_a["participant_token"]) is not None
    assert host_access_a.runtime is runtime_a


def test_host_close_revokes_credentials_removes_room_code_and_retains_runtime():
    services, runtime, create_response, host_access = create_multiplayer_context()
    guest_response, _ = join_participant(services, runtime)
    other_services, other_runtime, _, _ = create_multiplayer_context()
    room_code = runtime.room_code
    sessions_router = build_game_sessions_router(services.runtime_registry)
    close = endpoint(sessions_router, "/api/games/{game_id}/close")

    before = runtime.revision
    response = close(access=host_access, expected_revision=runtime.revision)
    assert response["revision"] == before + 1
    assert response["lifecycle"] == "closed"
    assert runtime.lifecycle is GameLifecycle.CLOSED
    assert services.runtime_registry.exists(runtime.game_id)
    assert other_services.runtime_registry.exists(other_runtime.game_id)

    with pytest.raises(KeyError):
        services.runtime_registry.resolve_room_code(room_code)

    with pytest.raises(HTTPException):
        resolve_runtime_access(
            registry=services.runtime_registry,
            game_id=runtime.game_id,
            participant_token=create_response["participant_token"],
        )
    assert runtime.resolve_credential(guest_response["participant_token"]) is None

    join = endpoint(sessions_router, "/api/games/join")
    with pytest.raises(HTTPException) as join_after_close:
        join(JoinGameRequest(room_code=room_code, display_name="Late"))
    assert join_after_close.value.status_code == 404

    before_repeat = runtime.revision
    with pytest.raises(HTTPException) as repeated:
        close(access=host_access, expected_revision=runtime.revision)
    assert repeated.value.status_code == 409
    assert runtime.revision == before_repeat
    assert runtime.fault_info is None


def test_non_host_cannot_close_and_close_requires_expected_revision():
    services, runtime, _, _ = create_multiplayer_context()
    _, guest_access = join_participant(services, runtime)
    sessions_router = build_game_sessions_router(services.runtime_registry)
    close = endpoint(sessions_router, "/api/games/{game_id}/close")

    with pytest.raises(HTTPException) as non_host:
        close(access=guest_access, expected_revision=runtime.revision)
    assert non_host.value.status_code == 403
    assert runtime.lifecycle is GameLifecycle.LOBBY

    with pytest.raises(HTTPException) as missing:
        close(access=guest_access)
    assert missing.value.status_code in {400, 409}


def test_hotseat_ownership_and_start_regression():
    services = create_karak_service_container()
    runtime, token = create_hotseat_runtime(host_display_name="Local Admin", player_ids=[])
    services.runtime_registry.register(runtime)
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=token,
    )
    lobby_router = build_lobby_router(services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    add_response = add(
        AddHotseatPlayerRequest(display_name="Aderyn"),
        access=access,
        expected_revision=runtime.revision,
    )
    player_id = add_response["lobby_state"]["players"][0]["player_id"]
    assert runtime.participation_mode is ParticipationMode.HOTSEAT
    assert runtime.seat_ownership.owner_of(player_id) == runtime.host_participant_id

    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
        access=access,
        expected_revision=runtime.revision,
    )
    projection = project_lobby_participation(access)
    assert projection["permissions"]["can_start_game"] is True
    assert projection["self"]["owned_player_ids"] == [player_id]

    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    response = start(StartGameRequest(runtime_config=None), access=access, expected_revision=runtime.revision)
    assert response["ok"] is True
    assert runtime.lifecycle is GameLifecycle.IN_GAME

