from __future__ import annotations

import pytest
from fastapi import HTTPException
from starlette.responses import Response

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
    SetRuntimeConfigRequest,
    StartGameRequest,
    build_lobby_router,
)
from app.bootstrap import BootstrapService
from app.karak_router_bundle import create_karak_service_container
from app.runtime import GameLifecycle
from app.runtime.game_sessions import project_lobby_participation
from app.runtime.session import resolve_runtime_access, run_runtime_mutation


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def create_hotseat_context():
    services = create_karak_service_container()
    bootstrap_router = build_bootstrap_router(
        bootstrap_service=services.bootstrap,
        runtime_registry=services.runtime_registry,
    )
    response = endpoint(bootstrap_router, "/api/bootstrap/hotseat")(
        BootstrapHotseatRequest(player_name="Local Admin")
    )
    runtime = services.runtime_registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=response["participant_token"],
    )
    return services, runtime, response, access


def create_multiplayer_context():
    services = create_karak_service_container()
    router = build_game_sessions_router(services.runtime_registry)
    response = endpoint(router, "/api/games")(
        CreateGameRequest(participation_mode="multiplayer", display_name="Host")
    )
    runtime = services.runtime_registry.get(response["game_id"])
    access = resolve_runtime_access(
        registry=services.runtime_registry,
        game_id=runtime.game_id,
        participant_token=response["participant_token"],
    )
    return services, runtime, response, access


def first_profession(runtime) -> str:
    return runtime.lobby.get_character_catalog()[0]["profession"]


def test_state_projection_since_revision_contract_and_non_mutation():
    services, runtime, response, access = create_hotseat_context()
    lobby_router = build_lobby_router(services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    add(AddHotseatPlayerRequest(display_name="Aderyn"), access=access, expected_revision=runtime.revision)
    before_revision = runtime.revision
    before_lobby = repr(runtime.lobby.get_state())
    before_graph = repr(runtime.graph.serialize())

    state_router = build_game_sessions_router(services.runtime_registry)
    get_state = endpoint(state_router, "/api/games/{game_id}/state", method="GET")

    full = get_state(since_revision=None, access=access)
    assert full["revision"] == before_revision
    assert full["self"]["participant_id"] == response["participant"]["participant_id"]
    assert response["participant_token"] not in repr(full)
    assert "credential_digest" not in repr(full)

    matching = get_state(since_revision=before_revision, access=access)
    assert isinstance(matching, Response)
    assert matching.status_code == 204

    assert get_state(since_revision=before_revision - 1, access=access)["revision"] == before_revision
    assert get_state(since_revision=before_revision + 99, access=access)["revision"] == before_revision
    assert runtime.revision == before_revision
    assert repr(runtime.lobby.get_state()) == before_lobby
    assert repr(runtime.graph.serialize()) == before_graph


def test_projection_permissions_for_hotseat_and_multiplayer_start_policy():
    hotseat_services, hotseat, _, hotseat_access = create_hotseat_context()
    lobby_router = build_lobby_router(hotseat_services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    add(AddHotseatPlayerRequest(display_name="Aderyn"), access=hotseat_access, expected_revision=hotseat.revision)
    player_id = hotseat.lobby.get_state()["players"][0]["player_id"]
    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(hotseat)),
        access=hotseat_access,
        expected_revision=hotseat.revision,
    )

    hotseat_projection = project_lobby_participation(hotseat_access)
    assert hotseat_projection["self"]["owned_player_ids"] == [player_id]
    assert hotseat_projection["permissions"]["can_configure"] is True
    assert hotseat_projection["permissions"]["can_start_game"] is True

    _, multiplayer, _, multiplayer_access = create_multiplayer_context()
    multiplayer_projection = project_lobby_participation(multiplayer_access)
    assert multiplayer_projection["permissions"]["can_configure"] is True
    assert multiplayer_projection["permissions"]["can_start_game"] is False


def test_expected_revision_missing_malformed_and_conflict_do_not_mutate_or_fault():
    _, runtime, _, _ = create_hotseat_context()
    before = runtime.revision

    with pytest.raises(HTTPException) as missing:
        run_runtime_mutation(
            runtime=runtime,
            command_name="test",
            operation=lambda: runtime.lobby.add_hotseat_player("Aderyn"),
            require_expected_revision=True,
        )
    assert missing.value.status_code == 428

    with pytest.raises(HTTPException) as malformed:
        run_runtime_mutation(
            runtime=runtime,
            command_name="test",
            operation=lambda: runtime.lobby.add_hotseat_player("Aderyn"),
            expected_revision="bad",
            require_expected_revision=True,
        )
    assert malformed.value.status_code == 400

    with pytest.raises(HTTPException) as stale:
        run_runtime_mutation(
            runtime=runtime,
            command_name="test",
            operation=lambda: runtime.lobby.add_hotseat_player("Aderyn"),
            expected_revision=before - 1,
            require_expected_revision=True,
        )
    assert stale.value.status_code == 409
    assert stale.value.detail["current_revision"] == before

    with pytest.raises(HTTPException) as future:
        run_runtime_mutation(
            runtime=runtime,
            command_name="test",
            operation=lambda: runtime.lobby.add_hotseat_player("Aderyn"),
            expected_revision=before + 1,
            require_expected_revision=True,
        )
    assert future.value.status_code == 409
    assert future.value.detail["current_revision"] == before

    assert runtime.revision == before
    assert runtime.lifecycle is GameLifecycle.LOBBY
    assert runtime.lobby.get_state()["players"] == []


def test_matching_expected_revision_succeeds_once_and_domain_rejection_does_not_increment():
    _, runtime, _, access = create_hotseat_context()
    lobby_router = build_lobby_router(create_hotseat_context()[0].runtime_registry)

    # Use a router from the same registry for direct endpoint behavior.
    services, runtime, _, access = create_hotseat_context()
    lobby_router = build_lobby_router(services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")

    response = add(
        AddHotseatPlayerRequest(display_name="Aderyn"),
        access=access,
        expected_revision=runtime.revision,
    )
    assert response["revision"] == 1
    assert runtime.revision == 1

    set_config = endpoint(lobby_router, "/api/games/{game_id}/lobby/set_runtime_config")
    with pytest.raises(HTTPException) as rejected:
        set_config(
            SetRuntimeConfigRequest(runtime_config={"bad": {}}),
            access=access,
            expected_revision=runtime.revision,
        )
    assert rejected.value.status_code == 400
    assert runtime.revision == 1


def test_hotseat_phase2_mutations_keep_existing_behavior_with_revision_header():
    services, runtime, _, access = create_hotseat_context()
    lobby_router = build_lobby_router(services.runtime_registry)

    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    add_response = add(
        AddHotseatPlayerRequest(display_name="Aderyn"),
        access=access,
        expected_revision=runtime.revision,
    )
    player_id = add_response["lobby_state"]["players"][0]["player_id"]
    assert runtime.seat_ownership.owner_of(player_id) == runtime.host_participant_id

    assign = endpoint(lobby_router, "/api/games/{game_id}/lobby/assign_profession")
    assign(
        AssignProfessionRequest(player_id=player_id, profession=first_profession(runtime)),
        access=access,
        expected_revision=runtime.revision,
    )

    config = runtime.lobby.get_runtime_config()
    config["GENERAL"]["stage3a2_marker"] = "ok"
    set_config = endpoint(lobby_router, "/api/games/{game_id}/lobby/set_runtime_config")
    set_config(
        SetRuntimeConfigRequest(runtime_config=config),
        access=access,
        expected_revision=runtime.revision,
    )

    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")
    started = start(StartGameRequest(runtime_config=None), access=access, expected_revision=runtime.revision)
    assert started["ok"] is True
    assert runtime.lifecycle is GameLifecycle.IN_GAME


def test_remove_and_reset_phase2_mutations_use_revision_contract():
    services, runtime, _, access = create_hotseat_context()
    lobby_router = build_lobby_router(services.runtime_registry)
    add = endpoint(lobby_router, "/api/games/{game_id}/lobby/add_hotseat_player")
    added = add(AddHotseatPlayerRequest(display_name="Aderyn"), access=access, expected_revision=runtime.revision)
    player_id = added["lobby_state"]["players"][0]["player_id"]

    remove = endpoint(lobby_router, "/api/games/{game_id}/lobby/remove_player/{player_id}")
    remove(player_id, access=access, expected_revision=runtime.revision)
    assert runtime.seat_ownership.owner_of(player_id) is None

    reset = endpoint(lobby_router, "/api/games/{game_id}/lobby/reset_to_phase1")
    reset(access=access, expected_revision=runtime.revision)
    assert runtime.lifecycle is GameLifecycle.CLOSED
    assert not services.runtime_registry.exists(runtime.game_id)


def test_multiplayer_start_remains_rejected_with_expected_revision():
    _, runtime, _, access = create_multiplayer_context()
    lobby_router = build_lobby_router(create_multiplayer_context()[0].runtime_registry)
    services, runtime, _, access = create_multiplayer_context()
    lobby_router = build_lobby_router(services.runtime_registry)
    start = endpoint(lobby_router, "/api/games/{game_id}/lobby/start_game")

    with pytest.raises(HTTPException) as blocked:
        start(StartGameRequest(runtime_config=None), access=access, expected_revision=runtime.revision)
    assert blocked.value.status_code == 409
    assert runtime.lifecycle is GameLifecycle.LOBBY
    assert runtime.revision == 0


def test_frontend_phase2_revision_polling_contract_is_present():
    context_js = open("app/static/js/karak_game_context.js", encoding="utf-8").read()
    auth_js = open("app/static/js/karak_auth.js", encoding="utf-8").read()
    phase2_js = open("app/static/js/phase2_lobby.js", encoding="utf-8").read()
    phase2_html = open("app/templates/phase2_lobby.html", encoding="utf-8").read()

    assert "getLastRevision" in context_js
    assert "setLastRevision" in context_js
    assert "X-Karak-Expected-Revision" in context_js
    assert "withExpectedRevisionHeader" in auth_js
    assert "isGameScopedLobbyMutation" in auth_js
    assert "karakGameStateApiPath" in phase2_js
    assert "since_revision" in phase2_js
    assert "response.status === 204" in phase2_js
    assert "lobbyPollInFlight" in phase2_js
    assert "lobbyPollStarted" in phase2_js
    assert "projection.revision < currentRevision" in phase2_js
    assert "reloadAuthoritativeLobby" in phase2_js
    assert "mutateLobby" in phase2_js
    assert "phase2_lobby.js?v={{ karak_asset_version }}" in phase2_html
    assert "karak_auth.js?v={{ karak_asset_version }}" in phase2_html
