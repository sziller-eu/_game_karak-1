from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.bootstrap import BootstrapService
from app.dto import BootstrapHotseatRequest
from app.routers.router_game_sessions import (
    CreateGameRequest,
    JoinGameRequest,
    build_game_sessions_router,
)
from app.routers.router_phase1_bootstrap import build_bootstrap_router
from app.routers.router_phase2_lobby import (
    AddHotseatPlayerRequest,
    AssignProfessionRequest,
    StartGameRequest,
    build_lobby_router,
)
from app.runtime import (
    GameLifecycle,
    GameRuntime,
    InMemoryGameRuntimeRegistry,
    ParticipationMode,
    create_hotseat_runtime,
    normalize_room_code,
)
from app.runtime.game_sessions import (
    create_runtime_session,
    join_multiplayer_runtime,
    project_lobby_participation,
)
from app.runtime.registry import generate_room_code
from app.runtime.session import resolve_runtime_access


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def create_multiplayer_via_route(registry: InMemoryGameRuntimeRegistry | None = None):
    registry = registry or InMemoryGameRuntimeRegistry()
    router = build_game_sessions_router(registry)
    response = endpoint(router, "/api/games")(
        CreateGameRequest(participation_mode="multiplayer", display_name="Host")
    )
    runtime = registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=registry,
        game_id=response["game_id"],
        participant_token=response["participant_token"],
    )
    return registry, runtime, response, access


def first_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[0]["profession"]


def test_participation_modes_are_runtime_level_and_hotseat_remains_representable():
    hotseat, _ = create_hotseat_runtime(host_display_name="Local Admin", player_ids=["p1"])
    registry, multiplayer, _, _ = create_multiplayer_via_route()

    assert hotseat.participation_mode is ParticipationMode.HOTSEAT
    assert multiplayer.participation_mode is ParticipationMode.MULTIPLAYER
    assert not hasattr(hotseat.graph, "participation_mode")
    assert len(hotseat.participants) == 1
    assert hotseat.seat_ownership.owner_of("p1") == hotseat.host_participant_id
    assert registry.exists(multiplayer.game_id)


def test_room_code_generation_normalization_and_registry_lookup_are_secondary():
    registry = InMemoryGameRuntimeRegistry()
    runtime, _ = registry.create_multiplayer_runtime(host_display_name="Host")

    assert runtime.room_code
    assert runtime.room_code != runtime.game_id
    assert len(runtime.room_code) == 6
    assert runtime.room_code == normalize_room_code(f" {runtime.room_code.lower()} ")
    assert registry.resolve_room_code(runtime.room_code) is runtime

    other, _ = registry.create_multiplayer_runtime(host_display_name="Other")
    assert other.room_code != runtime.room_code

    duplicate, _ = GameRuntime.create(
        host_display_name="Duplicate",
        participation_mode=ParticipationMode.MULTIPLAYER,
        room_code=runtime.room_code,
    )
    with pytest.raises(ValueError, match="Room code already registered"):
        registry.register(duplicate, room_code=runtime.room_code)

    assert all(ch not in generate_room_code(length=64) for ch in "01IO")


def test_hotseat_runtime_is_not_joinable_by_room_code_and_lookup_can_be_removed():
    registry = InMemoryGameRuntimeRegistry()
    hotseat, _ = create_hotseat_runtime(host_display_name="Local Admin", player_ids=[])

    with pytest.raises(ValueError, match="Only multiplayer"):
        registry.register(hotseat, room_code="ABCD23")

    runtime, _ = registry.create_multiplayer_runtime(host_display_name="Host")
    assert registry.resolve_room_code(runtime.room_code) is runtime

    registry.remove_room_code(runtime.room_code)

    with pytest.raises(KeyError):
        registry.resolve_room_code(runtime.room_code)


def test_removing_runtime_removes_room_code_lookup():
    registry = InMemoryGameRuntimeRegistry()
    runtime, _ = registry.create_multiplayer_runtime(host_display_name="Host")
    room_code = runtime.room_code

    registry.remove(runtime.game_id)

    with pytest.raises(KeyError):
        registry.resolve_room_code(room_code)
    assert runtime.lifecycle is GameLifecycle.CLOSED


def test_multiplayer_create_endpoint_registers_host_and_returns_token_once():
    registry, runtime, response, _ = create_multiplayer_via_route()

    assert registry.exists(response["game_id"])
    assert response["participation_mode"] == "multiplayer"
    assert response["lifecycle"] == "lobby"
    assert response["participant"]["is_host"] is True
    assert response["participant"]["display_name"] == "Host"
    assert response["participant_token"]
    assert response["participant_token"] != response["room_code"]
    assert response["participant_token"] not in repr(runtime.to_safe_state())
    assert "credential_digest" not in repr(runtime.to_safe_state())
    assert runtime.revision == 0


def test_joinable_room_discovery_uses_human_name_and_exposes_only_safe_lobby_data():
    registry = InMemoryGameRuntimeRegistry()
    router = build_game_sessions_router(registry)
    create = endpoint(router, "/api/games")
    list_joinable = endpoint(router, "/api/games/joinable", method="GET")

    response = create(
        CreateGameRequest(
            participation_mode="multiplayer",
            display_name="Alice",
            room_name="  Friday   Family Game  ",
        )
    )
    create(CreateGameRequest(participation_mode="hotseat", display_name="Local Admin"))

    assert response["room_name"] == "Friday Family Game"
    discovery = list_joinable()
    assert discovery == {
        "ok": True,
        "rooms": [
            {
                "room_name": "Friday Family Game",
                "room_code": response["room_code"],
                "host_display_name": "Alice",
                "participant_count": 1,
            }
        ],
    }
    assert "participant_token" not in repr(discovery)
    assert "game_id" not in repr(discovery)


def test_active_room_names_are_unique_and_non_lobby_games_disappear_from_discovery():
    registry = InMemoryGameRuntimeRegistry()
    router = build_game_sessions_router(registry)
    create = endpoint(router, "/api/games")
    list_joinable = endpoint(router, "/api/games/joinable", method="GET")

    first = create(
        CreateGameRequest(
            participation_mode="multiplayer",
            display_name="Alice",
            room_name="Family Game",
        )
    )
    with pytest.raises(HTTPException) as duplicate:
        create(
            CreateGameRequest(
                participation_mode="multiplayer",
                display_name="Bob",
                room_name=" family   game ",
            )
        )
    assert duplicate.value.status_code == 400
    assert "already used" in duplicate.value.detail

    runtime = registry.get(first["game_id"])
    runtime.lifecycle = GameLifecycle.IN_GAME
    assert list_joinable() == {"ok": True, "rooms": []}


def test_creating_multiplayer_game_does_not_affect_existing_hotseat_game():
    registry = InMemoryGameRuntimeRegistry()
    hotseat, hotseat_token = create_runtime_session(
        registry=registry,
        participation_mode=ParticipationMode.HOTSEAT,
        display_name="Local Admin",
    )
    multiplayer, _ = create_runtime_session(
        registry=registry,
        participation_mode=ParticipationMode.MULTIPLAYER,
        display_name="Host",
    )

    assert registry.get(hotseat.game_id) is hotseat
    assert registry.get(multiplayer.game_id) is multiplayer
    assert hotseat.participation_mode is ParticipationMode.HOTSEAT
    assert hotseat.room_code is None
    assert hotseat.resolve_credential(hotseat_token) is not None


def test_legacy_hotseat_endpoint_delegates_to_generalized_creation_layer():
    registry = InMemoryGameRuntimeRegistry()
    router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=registry,
    )

    response = endpoint(router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Local Admin")
    )
    runtime = registry.get(response["game_id"])

    assert runtime.participation_mode is ParticipationMode.HOTSEAT
    assert response["participation_mode"] == "hotseat"
    assert response["participant_token"]
    assert runtime.room_code is None


def test_valid_join_creates_distinct_participant_without_seat_and_increments_once():
    registry, runtime, create_response, _ = create_multiplayer_via_route()
    join_router = build_game_sessions_router(registry)

    response = endpoint(join_router, "/api/games/join")(
        JoinGameRequest(room_code=runtime.room_code.lower(), display_name="Guest")
    )

    assert response["game_id"] == runtime.game_id
    assert response["participant"]["is_host"] is False
    assert response["participant"]["display_name"] == "Guest"
    assert response["participant"]["owned_player_ids"] == []
    assert response["participant"]["participant_id"] != create_response["participant"]["participant_id"]
    assert response["participant_token"]
    assert response["participant_token"] != runtime.room_code
    assert runtime.revision == 1

    resolution = runtime.resolve_credential(response["participant_token"])
    assert resolution is not None
    assert resolution.participant_id == response["participant"]["participant_id"]


def test_join_rejections_do_not_increment_revision_or_create_participant():
    registry, runtime, _, _ = create_multiplayer_via_route()

    with pytest.raises(HTTPException) as invalid_room:
        join_multiplayer_runtime(registry=registry, room_code="missing", display_name="Guest")
    assert invalid_room.value.status_code == 404
    assert runtime.revision == 0
    assert len(runtime.participants) == 1

    join_multiplayer_runtime(registry=registry, room_code=runtime.room_code, display_name="Guest")
    assert runtime.revision == 1
    participant_count = len(runtime.participants)

    with pytest.raises(HTTPException) as duplicate:
        join_multiplayer_runtime(registry=registry, room_code=runtime.room_code, display_name=" guest ")
    assert duplicate.value.status_code == 400
    assert "already used" in duplicate.value.detail
    assert runtime.revision == 1
    assert len(runtime.participants) == participant_count


def test_join_outside_lobby_or_faulted_runtime_is_rejected_without_revision():
    registry, runtime, _, _ = create_multiplayer_via_route()

    runtime.lifecycle = GameLifecycle.IN_GAME
    with pytest.raises(HTTPException) as in_game:
        join_multiplayer_runtime(registry=registry, room_code=runtime.room_code, display_name="Guest")
    assert in_game.value.status_code == 409
    assert runtime.revision == 0

    runtime.lifecycle = GameLifecycle.FAULTED
    with pytest.raises(HTTPException) as faulted:
        join_multiplayer_runtime(registry=registry, room_code=runtime.room_code, display_name="Guest")
    assert faulted.value.status_code == 404
    assert runtime.revision == 0


def test_join_in_one_game_does_not_alter_another_and_tokens_are_scoped():
    registry, runtime_a, _, _ = create_multiplayer_via_route()
    _, runtime_b, _, _ = create_multiplayer_via_route(registry)

    response = join_multiplayer_runtime(
        registry=registry,
        room_code=runtime_a.room_code,
        display_name="Guest A",
    )

    assert runtime_a.revision == 1
    assert runtime_b.revision == 0
    assert len(runtime_a.participants) == 2
    assert len(runtime_b.participants) == 1
    assert runtime_a.resolve_credential(response["participant_token"]) is not None
    assert runtime_b.resolve_credential(response["participant_token"]) is None


def test_projection_identifies_self_and_exposes_no_credentials_or_hidden_engine_state():
    registry, runtime, host_response, host_access = create_multiplayer_via_route()
    guest_response = join_multiplayer_runtime(
        registry=registry,
        room_code=runtime.room_code,
        display_name="Guest",
    )
    guest_access = resolve_runtime_access(
        registry=registry,
        game_id=runtime.game_id,
        participant_token=guest_response["participant_token"],
    )
    runtime.assign_seat(player_id="p1", participant_id=guest_access.participant.participant_id)
    before_revision = runtime.revision
    before_players = list(runtime.graph.players)

    projection = project_lobby_participation(guest_access)
    rendered = repr(projection)

    assert projection["self"]["participant_id"] == guest_response["participant"]["participant_id"]
    assert projection["participants"][0]["participant_id"] == host_response["participant"]["participant_id"]
    assert {p["display_name"] for p in projection["participants"]} == {"Host", "Guest"}
    assert projection["self"]["owned_player_ids"] == ["p1"]
    assert guest_response["participant_token"] not in rendered
    assert host_response["participant_token"] not in rendered
    assert "credential_digest" not in rendered
    assert "tiles_pool" not in rendered
    assert runtime.revision == before_revision
    assert list(runtime.graph.players) == before_players

    hotseat, token = create_hotseat_runtime(host_display_name="Local Admin", player_ids=["p1", "p2"])
    hotseat_access = resolve_runtime_access(
        registry=registry,
        game_id=registry.register(hotseat).game_id,
        participant_token=token,
    )
    hotseat_projection = project_lobby_participation(hotseat_access)
    assert hotseat_projection["participation_mode"] == "hotseat"
    assert hotseat_projection["self"]["owned_player_ids"] == ["p1", "p2"]


def test_credential_revoke_and_participant_remove_are_explicit_runtime_apis():
    registry, runtime, _, _ = create_multiplayer_via_route()
    joined = join_multiplayer_runtime(
        registry=registry,
        room_code=runtime.room_code,
        display_name="Guest",
    )
    participant_id = joined["participant"]["participant_id"]
    token = joined["participant_token"]
    runtime.assign_seat(player_id="p1", participant_id=participant_id)

    assert runtime.resolve_credential(token) is not None
    removed = runtime.remove_participant(participant_id)

    assert removed.participant_id == participant_id
    assert participant_id not in runtime.participants
    assert runtime.resolve_credential(token) is None
    assert runtime.seat_ownership.owner_of("p1") is None


def test_multiplayer_start_is_rejected_without_revision_or_lifecycle_change_and_hotseat_still_starts():
    registry, multiplayer, _, multiplayer_access = create_multiplayer_via_route()
    lobby_router = build_lobby_router(registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")

    with pytest.raises(HTTPException) as blocked:
        start(
            StartGameRequest(runtime_config=None),
            access=multiplayer_access,
            expected_revision=multiplayer.revision,
        )
    assert blocked.value.status_code == 409
    assert multiplayer.lifecycle is GameLifecycle.LOBBY
    assert multiplayer.revision == 0

    hotseat, hotseat_token = create_hotseat_runtime(host_display_name="Local Admin", player_ids=[])
    registry.register(hotseat)
    hotseat_access = resolve_runtime_access(
        registry=registry,
        game_id=hotseat.game_id,
        participant_token=hotseat_token,
    )
    add_player = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    add_response = add_player(
        AddHotseatPlayerRequest(display_name="Aderyn"),
        access=hotseat_access,
        expected_revision=hotseat.revision,
    )
    player_id = add_response["lobby_state"]["players"][0]["player_id"]
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(hotseat)),
        access=hotseat_access,
        expected_revision=hotseat.revision,
    )

    response = start(
        StartGameRequest(runtime_config=None),
        access=hotseat_access,
        expected_revision=hotseat.revision,
    )
    assert response["ok"] is True
    assert hotseat.lifecycle is GameLifecycle.IN_GAME
