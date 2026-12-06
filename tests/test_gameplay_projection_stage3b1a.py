from __future__ import annotations

import copy

import pytest
from fastapi import HTTPException
from starlette.responses import Response

from app.bootstrap import BootstrapService
from app.dto import BootstrapHotseatRequest
from app.engine.runtime import TileNode, TurnActor, TurnState
from app.karak_router_bundle import create_karak_service_container
from app.routers.router_game_sessions import (
    CreateGameRequest,
    JoinGameRequest,
    build_game_sessions_router,
)
from app.routers.router_phase1_bootstrap import build_bootstrap_router
from app.routers.router_phase2_lobby import (
    AddHotseatPlayerRequest,
    AssignProfessionRequest,
    build_lobby_router,
)
from app.routers.router_phase3_game import build_game_router
from app.runtime import GameLifecycle, ParticipationMode
from app.runtime.projections import (
    engine_player_id_to_runtime_seat_id,
    project_runtime_state,
    runtime_seat_id_to_engine_player_id,
)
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


def create_started_hotseat(player_count: int = 1):
    services = create_karak_service_container()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    lobby_router = build_lobby_router(services.runtime_registry)

    response = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Local Admin")
    )
    runtime = services.runtime_registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=response["participant_token"],
    )
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")

    professions = [first_profession(runtime), second_profession(runtime)]
    for idx in range(player_count):
        add(
            AddHotseatPlayerRequest(display_name=f"Player {idx + 1}"),
            access=access,
            expected_revision=runtime.revision,
        )
        player_id = runtime.lobby.get_state()["players"][-1]["player_id"]
        assign(
            AssignProfessionRequest(player_id=player_id, profession=professions[idx % len(professions)]),
            access=access,
            expected_revision=runtime.revision,
        )

    start(access=access, expected_revision=runtime.revision)
    return services, runtime, response, access


def create_multiplayer_runtime_in_game():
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
    players[0]["profession"] = first_profession(runtime)
    players[1]["profession"] = second_profession(runtime)
    runtime.assign_seat(player_id=players[0]["player_id"], participant_id=runtime.host_participant_id)
    runtime.assign_seat(
        player_id=players[1]["player_id"],
        participant_id=guest_response["participant"]["participant_id"],
    )
    runtime.graph.setup_players_from_lobby(players)
    runtime.lifecycle = GameLifecycle.IN_GAME
    return services, runtime, host_response, guest_response, host_access, guest_access


def test_in_game_state_endpoint_returns_gameplay_projection_and_since_revision():
    services, runtime, response, access = create_started_hotseat()
    router = build_game_sessions_router(services.runtime_registry)
    get_state = endpoint(router, "/api/games/{game_id}/state", method="GET")

    projection = get_state(since_revision=None, access=access)
    assert projection["revision"] == runtime.revision
    assert projection["lifecycle"] == GameLifecycle.IN_GAME.value
    assert projection["participation_mode"] == ParticipationMode.HOTSEAT.value
    assert projection["self"]["participant_id"] == response["participant"]["participant_id"]
    assert "game" in projection
    assert "map" in projection["game"]
    assert "players" in projection["game"]
    assert "turn" in projection["game"]
    assert "inventory" in projection["game"]
    assert projection["permissions"]["can_act"] is True

    matching = get_state(since_revision=runtime.revision, access=access)
    assert isinstance(matching, Response)
    assert matching.status_code == 204
    assert get_state(since_revision=runtime.revision - 1, access=access)["revision"] == runtime.revision
    assert get_state(since_revision=runtime.revision + 10, access=access)["revision"] == runtime.revision
    assert runtime.revision == projection["revision"]


def test_gameplay_projection_rejects_invalid_or_cross_game_credential():
    services_a, runtime_a, response_a, access_a = create_started_hotseat()
    services_b, runtime_b, response_b, _ = create_started_hotseat()
    get_state_a = endpoint(build_game_sessions_router(services_a.runtime_registry), "/api/games/{game_id}/state", method="GET")

    assert get_state_a(since_revision=None, access=access_a)["game_id"] == runtime_a.game_id

    with pytest.raises(HTTPException) as invalid:
        resolve_runtime_access(
            registry=services_a.runtime_registry,
            game_id=runtime_a.game_id,
            participant_token="wrong-token",
        )
    assert invalid.value.status_code == 403

    with pytest.raises(HTTPException) as mismatch:
        resolve_runtime_access(
            registry=services_a.runtime_registry,
            game_id=runtime_a.game_id,
            participant_token=response_b["participant_token"],
        )
    assert mismatch.value.status_code == 403
    assert runtime_b.game_id != runtime_a.game_id


def test_projection_read_does_not_create_entrance_or_mutate_compat_fields_or_actors():
    services, runtime, _, access = create_started_hotseat()
    runtime.graph.tiles.clear()
    runtime.graph.pending_tiles.clear()
    runtime.graph.player_x = 99
    runtime.graph.player_y = 88
    runtime.graph.turn_actors.clear()
    before_revision = runtime.revision

    projection = project_runtime_state(access)

    assert projection["game"]["map"]["tiles"] == {}
    assert runtime.graph.tiles == {}
    assert runtime.graph.pending_tiles == {}
    assert runtime.graph.player_x == 99
    assert runtime.graph.player_y == 88
    assert runtime.graph.turn_actors == []
    assert runtime.revision == before_revision


def test_repeated_projection_reads_do_not_change_graph_or_pools_or_turn_state():
    _, runtime, _, access = create_started_hotseat()
    before_tiles = repr(runtime.graph.tiles)
    before_pending = repr(runtime.graph.pending_tiles)
    before_tile_pool = copy.deepcopy(runtime.graph.tile_pool)
    before_entity_pool = copy.deepcopy(runtime.graph.entity_pool)
    before_turn = repr(runtime.graph.turn_state)
    before_fight = repr(runtime.graph.current_fight_state)
    before_revision = runtime.revision

    project_runtime_state(access)
    project_runtime_state(access)

    assert repr(runtime.graph.tiles) == before_tiles
    assert repr(runtime.graph.pending_tiles) == before_pending
    assert runtime.graph.tile_pool == before_tile_pool
    assert runtime.graph.entity_pool == before_entity_pool
    assert repr(runtime.graph.turn_state) == before_turn
    assert repr(runtime.graph.current_fight_state) == before_fight
    assert runtime.revision == before_revision


def test_projection_output_is_detached_from_tile_player_pending_and_fight_collections():
    _, runtime, _, access = create_started_hotseat()
    tile = next(iter(runtime.graph.tiles.values()))
    tile.object_id = "sword"
    runtime.graph.turn_state.pending_poison_choice = {"source": "GiantSnake", "options": [{"skill": "x"}]}
    projection = project_runtime_state(access)

    tile_key = next(iter(projection["game"]["map"]["tiles"]))
    projection["game"]["map"]["tiles"][tile_key]["doors"]["N"] = not projection["game"]["map"]["tiles"][tile_key]["doors"]["N"]
    projection["game"]["players"][0]["inventory"]["weapon_slots"].append("Mutated")
    projection["game"]["turn"]["pending_poison_choice"]["options"][0]["skill"] = "changed"

    assert projection["game"]["map"]["tiles"][tile_key]["doors"] is not tile.doors
    assert "Mutated" not in runtime.graph.players[0].inventory.weapon_slots
    assert runtime.graph.turn_state.pending_poison_choice["options"][0]["skill"] == "x"

    prior_projection = project_runtime_state(access)
    runtime.graph.players[0].inventory.weapon_slots.append("Sword")
    assert "Sword" not in prior_projection["game"]["players"][0]["inventory"]["weapon_slots"]


def test_projection_excludes_hidden_and_credential_state():
    _, runtime, response, access = create_started_hotseat()
    runtime.graph.tile_pocket = [{"archetype_id": "secret"}]
    runtime.graph.entity_choices = [{"entity_id": "secret"}]

    projection = project_runtime_state(access)
    serialized = repr(projection)

    assert "tile_pool" not in serialized
    assert "entity_pool" not in serialized
    assert "random" not in serialized.lower()
    assert "tile_pocket" not in serialized
    assert "entity_choices" not in serialized
    assert response["participant_token"] not in serialized
    assert "credential_digest" not in serialized
    assert "_credential_records" not in serialized


def test_scout_pocket_visible_only_to_owner_and_hotseat_owner_sees_it():
    _, hotseat, _, hotseat_access = create_started_hotseat()
    hotseat.graph.players[0].store_scout_tile(
        {
            "archetype_id": "room_secret",
            "tile_type": "room",
            "img_base": "secret.png",
            "feature": "fountain",
            "doors": {"N": True},
        },
        capacity=3,
    )
    hotseat_projection = project_runtime_state(hotseat_access)
    assert hotseat_projection["game"]["players"][0]["scout_pocket"]["tiles"][0]["archetype_id"] == "room_secret"

    _, runtime, _, _, host_access, guest_access = create_multiplayer_runtime_in_game()
    runtime.graph.players[0].store_scout_tile(
        {
            "archetype_id": "host_secret",
            "tile_type": "room",
            "img_base": "secret.png",
            "doors": {"E": True},
        },
        capacity=3,
    )
    host_projection = project_runtime_state(host_access)
    guest_projection = project_runtime_state(guest_access)
    assert host_projection["game"]["players"][0]["scout_pocket"]["tiles"][0]["archetype_id"] == "host_secret"
    assert guest_projection["game"]["players"][0]["scout_pocket"]["redacted"] is True
    assert guest_projection["game"]["players"][0]["scout_pocket"]["tiles"] == []


def test_pending_choice_filtering_and_permissions_are_participant_aware():
    _, runtime, _, _, host_access, guest_access = create_multiplayer_runtime_in_game()
    runtime.graph.turn_state = TurnState(owner_player_id=1, turn_nr=1)
    runtime.graph.turn_state.pending_entity_choice = {
        "target_x": 1,
        "target_y": 0,
        "candidates": [{"entity_id": "secret_entity"}],
    }

    host_projection = project_runtime_state(host_access)
    guest_projection = project_runtime_state(guest_access)

    assert host_projection["permissions"]["can_act"] is True
    assert host_projection["permissions"]["active_owned_player_id"] == "p1"
    assert host_projection["permissions"]["pending_owned_player_id"] == "p1"
    assert host_projection["permissions"]["can_resolve_pending_choice"] is True
    assert host_projection["permissions"]["can_view_debug"] is False
    assert host_projection["game"]["pending"]["details"]["entity_choice"]["candidates"][0]["entity_id"] == "secret_entity"

    assert guest_projection["permissions"]["can_act"] is False
    assert guest_projection["permissions"]["active_owned_player_id"] is None
    assert guest_projection["permissions"]["pending_owned_player_id"] is None
    assert guest_projection["permissions"]["can_resolve_pending_choice"] is False
    assert guest_projection["game"]["pending"]["details"]["entity_choice"]["redacted"] is True
    assert "candidates" not in guest_projection["game"]["pending"]["details"]["entity_choice"]


def test_unresolvable_pending_owner_fails_closed_for_non_hotseat_participant():
    _, runtime, _, _, host_access, guest_access = create_multiplayer_runtime_in_game()
    runtime.graph.turn_state.pending_ko_reaction = {
        "affected_player_id": 999,
        "secret_options": ["hidden"],
    }
    projection = project_runtime_state(guest_access)
    assert projection["game"]["pending"]["details"]["ko_reaction"]["redacted"] is True
    assert "secret_options" not in projection["game"]["pending"]["details"]["ko_reaction"]

    hotseat_projection = project_runtime_state(host_access)
    assert hotseat_projection["game"]["pending"]["details"]["ko_reaction"]["redacted"] is True


def test_turn_actors_are_projected_without_lazy_rebuild():
    _, runtime, _, access = create_started_hotseat()
    runtime.graph.turn_actors = [TurnActor(kind="player", player_id=1)]

    projection = project_runtime_state(access)

    assert projection["game"]["turn_actors"][0]["player_id"] == 1
    assert runtime.graph.turn_actors == [TurnActor(kind="player", player_id=1)]


def test_seat_id_conversion_is_explicit_and_rejects_malformed_values():
    assert engine_player_id_to_runtime_seat_id(1) == "p1"
    assert runtime_seat_id_to_engine_player_id("p1") == 1
    with pytest.raises(ValueError):
        engine_player_id_to_runtime_seat_id(0)
    with pytest.raises(ValueError):
        runtime_seat_id_to_engine_player_id("1")


def test_multiplayer_start_remains_blocked_and_phase3_legacy_reads_remain_available():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    create = endpoint(sessions_router, "/api/games")
    response = create(CreateGameRequest(participation_mode="multiplayer", display_name="Host"))
    runtime = services.runtime_registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=response["participant_token"],
    )

    lobby_router = build_lobby_router(services.runtime_registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    with pytest.raises(HTTPException) as exc:
        start(access=access, expected_revision=runtime.revision)
    assert exc.value.status_code == 409
    assert runtime.lifecycle is GameLifecycle.LOBBY

    game_router = build_game_router(services.runtime_registry, {}, {}, lambda entity_id: {})
    assert endpoint(game_router, "/api/games/{game_id}/game/map", method="GET")
    assert endpoint(game_router, "/api/games/{game_id}/game/players", method="GET")
    assert endpoint(game_router, "/api/games/{game_id}/game/inventory", method="GET")
    assert endpoint(game_router, "/api/games/{game_id}/game/fight/state", method="GET")


def test_existing_lobby_projection_shape_remains_available():
    services = create_karak_service_container()
    sessions_router = build_game_sessions_router(services.runtime_registry)
    create = endpoint(sessions_router, "/api/games")
    response = create(CreateGameRequest(participation_mode="multiplayer", display_name="Host"))
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=response["game_id"],
        participant_token=response["participant_token"],
    )

    projection = endpoint(sessions_router, "/api/games/{game_id}/state", method="GET")(
        since_revision=None,
        access=access,
    )
    assert "lobby" in projection
    assert "game" not in projection
    assert projection["lifecycle"] == GameLifecycle.LOBBY.value
