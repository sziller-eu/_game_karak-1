from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.bootstrap import BootstrapService
from app.api import create_karak_app
from app.domain.game_entities import ASCII_TILES, ITEM_FEATURES, get_entity_by_id
from app.dto import BootstrapHotseatRequest
from app.karak_router_bundle import create_karak_service_container
from app.routers.router_phase1_bootstrap import build_bootstrap_router
from app.routers.router_phase2_lobby import (
    AddHotseatPlayerRequest,
    AssignProfessionRequest,
    SetRuntimeConfigRequest,
    StartGameRequest,
    build_lobby_router,
)
from app.routers.router_phase3_game import build_game_router
from app.routers.router_phase4_results import build_results_router
from app.runtime import GameLifecycle
from app.runtime.session import (
    RuntimeGraphProxy,
    bind_runtime_access,
    resolve_runtime_access,
    run_runtime_mutation,
)
from karak_shmc.module import KarakMountedApp
from shmc_routers.KarakRouter_class import KarakRouter


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def create_hotseat_via_route():
    services = create_karak_service_container()
    router = build_bootstrap_router(
        bootstrap_service=services.bootstrap,
        runtime_registry=services.runtime_registry,
    )
    start_hotseat = endpoint(router, "/api/bootstrap/hotseat")
    response = start_hotseat(BootstrapHotseatRequest(player_name="Local Admin"))
    runtime = services.runtime_registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=response["game_id"],
        participant_token=response["participant_token"],
    )
    return services, runtime, response, access


def first_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[0]["profession"]


def add_player(lobby_router, access, name: str):
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    return add(
        AddHotseatPlayerRequest(display_name=name),
        access=access,
        expected_revision=access.runtime.revision,
    )


def assign_first_profession(lobby_router, runtime, access, player_id: str):
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    return assign(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
        access=access,
        expected_revision=access.runtime.revision,
    )


def test_app_services_own_registry_not_global_graph_or_lobby():
    services = create_karak_service_container()

    assert hasattr(services, "runtime_registry")
    assert not hasattr(services, "graph")
    assert not hasattr(services, "lobby")


def test_game_scoped_routes_are_registered_without_legacy_game_routes():
    services = create_karak_service_container()
    lobby_router = build_lobby_router(services.runtime_registry)
    game_router = build_game_router(
        runtime_registry=services.runtime_registry,
        ascii_tiles=ASCII_TILES,
        item_features=ITEM_FEATURES,
        get_entity_by_id=get_entity_by_id,
    )
    results_router = build_results_router(services.runtime_registry)

    paths = {
        route.path
        for router in (lobby_router, game_router, results_router)
        for route in router.routes
    }

    assert "/api/games/{game_id}/lobby/state" in paths
    assert "/api/games/{game_id}/game/map" in paths
    assert "/api/games/{game_id}/results/state" in paths
    assert "/api/game/map" not in paths
    assert "/api/lobby/state" not in paths


def test_standalone_and_shmc_app_construction_remain_valid():
    app = create_karak_app()
    router = KarakRouter(
        name="karak",
        alias="Karak",
        db_fullname=None,
        db_style=None,
        frontend_base_path="/app/karak",
    )
    mounted = KarakMountedApp()

    assert app.title == "Karak / Sandbox - API"
    assert any(getattr(route, "path", "") == "/phase1" for route in app.routes)
    assert router.services.runtime_registry is not None
    assert mounted.get_app().title == "Karak / Sandbox - API"


def test_hotseat_start_creates_registered_runtime_and_returns_token_once():
    services, runtime, response, _ = create_hotseat_via_route()

    assert services.runtime_registry.exists(response["game_id"])
    assert response["participant_token"]
    assert response["participant"]["is_host"] is True
    assert response["participant_token"] != response["game_id"]
    assert runtime.lifecycle is GameLifecycle.LOBBY
    assert response["participant_token"] not in repr(runtime.to_safe_state())


def test_invalid_or_cross_game_participant_token_is_rejected():
    services, runtime_a, response_a, _ = create_hotseat_via_route()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    response_b = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Other")
    )

    with pytest.raises(HTTPException) as invalid:
        resolve_runtime_access(
            registry=services.runtime_registry,
            game_id=runtime_a.game_id,
            participant_token="bad-token",
        )
    assert invalid.value.status_code == 403

    with pytest.raises(HTTPException) as cross_game:
        resolve_runtime_access(
            registry=services.runtime_registry,
            game_id=response_b["game_id"],
            participant_token=response_a["participant_token"],
        )
    assert cross_game.value.status_code == 403


def test_hotseat_lobby_add_and_remove_updates_seat_ownership():
    services, runtime, _, access = create_hotseat_via_route()
    lobby_router = build_lobby_router(services.runtime_registry)

    add_response = add_player(lobby_router, access, "Aderyn")
    player_id = add_response["lobby_state"]["players"][0]["player_id"]

    assert runtime.seat_ownership.owner_of(player_id) == runtime.host_participant_id
    assert runtime.participants[runtime.host_participant_id].owned_player_ids == {player_id}

    remove = endpoint(lobby_router, "/api/games/{game_id}/lobby/remove_player/{player_id}")
    remove(player_id, access=access, expected_revision=runtime.revision)

    assert runtime.seat_ownership.owner_of(player_id) is None
    assert runtime.participants[runtime.host_participant_id].owned_player_ids == set()


def test_runtime_config_mutation_is_game_scoped_and_revisions_track_reads_and_writes():
    services, runtime_a, _, access_a = create_hotseat_via_route()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    response_b = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Other")
    )
    runtime_b = services.runtime_registry.get(response_b["game_id"])
    access_b = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime_b.game_id,
        participant_token=response_b["participant_token"],
    )
    lobby_router = build_lobby_router(services.runtime_registry)

    read = endpoint(lobby_router, "/api/games/{game_id}/lobby/runtime_config", method="GET")
    assert read(access=access_a)["revision"] == 0

    set_config = endpoint(lobby_router, "/api/games/{game_id}/lobby/set_runtime_config")
    config = runtime_a.lobby.get_runtime_config()
    config["GENERAL"]["room_x_karak_limit"] = 9
    set_config(
        SetRuntimeConfigRequest(runtime_config=config),
        access=access_a,
        expected_revision=runtime_a.revision,
    )

    assert runtime_a.revision == 1
    assert runtime_b.revision == 0
    assert runtime_a.lobby.get_runtime_config()["GENERAL"]["room_x_karak_limit"] == 9
    assert runtime_b.lobby.get_runtime_config()["GENERAL"]["room_x_karak_limit"] == 5

    with pytest.raises(HTTPException):
        set_config(
            SetRuntimeConfigRequest(runtime_config={"bad": {}}),
            access=access_b,
            expected_revision=runtime_b.revision,
        )
    assert runtime_b.revision == 0


def test_start_game_initializes_only_selected_runtime_graph_and_lifecycle():
    services, runtime_a, _, access_a = create_hotseat_via_route()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    response_b = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Other")
    )
    runtime_b = services.runtime_registry.get(response_b["game_id"])
    lobby_router = build_lobby_router(services.runtime_registry)

    add_response = add_player(lobby_router, access_a, "Aderyn")
    player_id = add_response["lobby_state"]["players"][0]["player_id"]
    assign_first_profession(lobby_router, runtime_a, access_a, player_id)

    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    start(StartGameRequest(runtime_config=None), access=access_a, expected_revision=runtime_a.revision)

    assert runtime_a.lifecycle is GameLifecycle.IN_GAME
    assert runtime_b.lifecycle is GameLifecycle.LOBBY
    assert len(runtime_a.graph.players) == 1
    assert len(runtime_b.graph.players) == 0


def test_game_scoped_read_and_mutation_target_selected_runtime():
    services, runtime_a, response_a, _ = create_hotseat_via_route()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    response_b = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Other")
    )
    runtime_b = services.runtime_registry.get(response_b["game_id"])
    runtime_a.graph.game_over = True
    runtime_b.graph.game_over = True

    game_router = build_game_router(
        runtime_registry=services.runtime_registry,
        ascii_tiles=ASCII_TILES,
        item_features=ITEM_FEATURES,
        get_entity_by_id=get_entity_by_id,
    )
    access_a = bind_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime_a.game_id,
        participant_token=response_a["participant_token"],
    )
    runtime_a.lifecycle = GameLifecycle.IN_GAME

    reset = endpoint(game_router, "/api/games/{game_id}/game/reset")
    reset(access=access_a, expected_revision=runtime_a.revision)

    assert runtime_a.graph.game_over is False
    assert runtime_b.graph.game_over is True
    assert runtime_a.revision == 1
    assert runtime_b.revision == 0


def test_results_are_runtime_scoped_and_restart_closes_one_runtime():
    services, runtime_a, response_a, access_a = create_hotseat_via_route()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=BootstrapService(),
        runtime_registry=services.runtime_registry,
    )
    response_b = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Other")
    )
    runtime_b = services.runtime_registry.get(response_b["game_id"])
    results_router = build_results_router(services.runtime_registry)

    state = endpoint(results_router, "/api/games/{game_id}/results/state", method="GET")
    assert state(access=access_a)["game_over"] is False

    restart = endpoint(results_router, "/api/games/{game_id}/results/restart_to_bootstrap")
    restart(access=access_a)

    assert runtime_a.lifecycle is GameLifecycle.CLOSED
    assert not services.runtime_registry.exists(runtime_a.game_id)
    assert services.runtime_registry.exists(runtime_b.game_id)


def test_different_game_mutations_do_not_share_one_runtime_lock():
    registry = create_karak_service_container().runtime_registry
    runtime_a, _ = registry.create_runtime(host_display_name="A")
    runtime_b, _ = registry.create_runtime(host_display_name="B")

    assert runtime_a.lock.acquire(blocking=False)
    try:
        result = run_runtime_mutation(
            runtime=runtime_b,
            command_name="test",
            operation=lambda: "ok",
        )
    finally:
        runtime_a.lock.release()

    assert result == "ok"
    assert runtime_b.revision == 1
    assert runtime_a.revision == 0


def test_unexpected_mutation_failure_faults_only_that_runtime():
    registry = create_karak_service_container().runtime_registry
    runtime_a, token_a = registry.create_runtime(host_display_name="A")
    runtime_b, _ = registry.create_runtime(host_display_name="B")

    def broken_operation():
        runtime_a.graph.game_over = True
        raise RuntimeError(f"broken token={token_a}")

    with pytest.raises(RuntimeError):
        run_runtime_mutation(
            runtime=runtime_a,
            command_name="broken_command",
            operation=broken_operation,
            fault_on_exception=True,
        )

    assert runtime_a.lifecycle is GameLifecycle.FAULTED
    assert runtime_a.revision == 1
    assert runtime_b.lifecycle is GameLifecycle.LOBBY
    assert runtime_b.revision == 0
    assert token_a not in repr(runtime_a.to_safe_summary())


def test_frontend_game_context_adapter_keeps_credentials_out_of_urls():
    context_js = open("app/static/js/karak_game_context.js", encoding="utf-8").read()
    auth_js = open("app/static/js/karak_auth.js", encoding="utf-8").read()
    phase1_js = open("app/static/js/phase1_bootstrap.js", encoding="utf-8").read()
    phase2_js = open("app/static/js/phase2_lobby.js", encoding="utf-8").read()

    assert "karak.participant_token" in context_js
    assert "X-Karak-Participant-Token" in context_js
    assert "/api/games/${encodeURIComponent(context.game_id)}/" in context_js
    assert "participant_token" not in context_js.split("return `/api/games", 1)[1]
    assert "withParticipantTokenHeader" in auth_js
    assert "karakSetGameContext(data.game_id, data.participant_token)" in phase1_js
    assert "karakGameStateApiPath" in phase2_js
    assert "since_revision" in phase2_js
