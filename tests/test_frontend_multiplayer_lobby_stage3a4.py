from __future__ import annotations

import pytest
from fastapi import HTTPException, Request

from app.routers.router_frontend import build_frontend_router


def read(path: str) -> str:
    return open(path, encoding="utf-8").read()


def route_endpoint(router, path: str):
    return next(route.endpoint for route in router.routes if getattr(route, "path", None) == path)


def request_for(path: str, query: bytes = b"", client_host: str = "127.0.0.1") -> Request:
    return Request(
        {
            "type": "http",
            "method": "GET",
            "path": path,
            "root_path": "",
            "scheme": "http",
            "query_string": query,
            "headers": [],
            "client": (client_host, 12345),
            "server": ("127.0.0.1", 8001),
        }
    )


def test_phase1_host_and_join_use_multiplayer_backend_and_context():
    html = read("app/templates/phase1_bootstrap.html")
    join_panel = read("app/templates/_phase1_join_panel.html")
    js = read("app/static/js/phase1_bootstrap.js")

    assert "Create Multiplayer Lobby" in html
    assert 'id="host-room-name"' in html
    assert '{% include "_phase1_join_panel.html" %}' in html
    assert "Join Multiplayer Lobby" in join_panel
    assert "host-url" not in html
    assert "join-url" not in html
    assert 'gamesApi()' in js
    assert 'participation_mode: "multiplayer"' in js
    assert 'gamesApi("/join")' in js
    assert "display_name" in js
    assert "room_code" in js
    assert "room_name" in js
    assert "storeCreatedGameContext(data)" in js
    assert "karakSetGameContext(data.game_id, data.participant_token)" in js
    assert "karakSetLastRevision(data.revision)" in js
    assert 'safeData.participant_token = "[redacted]"' in js
    assert "applyJoinQuery()" in js
    assert "URLSearchParams(window.location.search)" in js


def test_phase1_join_query_prefills_without_auto_submit_or_token_url():
    js = read("app/static/js/phase1_bootstrap.js")

    assert 'params.get("room") || params.get("join")' in js
    assert "joinRoom.value = roomCode.trim().toUpperCase()" in js
    assert "joinName.focus()" in js
    assert "applyJoinQuery();" in js
    join_query_block = js.split("function applyJoinQuery()", 1)[1].split("// ============================================================\n// Initial load", 1)[0]
    assert "karakFetch" not in join_query_block
    assert "participant_token" not in join_query_block


def test_phase2_join_url_and_participant_rendering_contract():
    html = read("app/templates/phase2_lobby.html")
    js = read("app/static/js/phase2_lobby.js")

    assert 'id="lobby-participation-bar"' in html
    assert 'id="participant-list"' in html
    assert "function buildJoinUrl()" in js
    assert "window.location.origin" in js
    assert "/join?room=" in js
    assert "encodeURIComponent(roomCode)" in js
    assert "participant_token" not in js.split("function buildJoinUrl()", 1)[1].split("async function copyJoinUrl", 1)[0]
    assert "navigator.clipboard.writeText(joinUrl)" in js
    assert "function renderParticipants()" in js
    assert "host" in js
    assert "you" in js
    assert "participantOwnedSeatLabels" in js
    assert "credential_digest" not in js


def test_phase2_permission_driven_lobby_controls_and_multiplayer_start_readiness():
    js = read("app/static/js/phase2_lobby.js")

    assert "currentPermissions().can_add_player" in js
    assert "currentPermissions().can_assign_profession" in js
    assert "can_remove_player" in js
    assert "can_assign_seat" in js
    assert "can_unassign_seat" in js
    assert "permissions.can_leave" in js
    assert "permissions.can_close" in js
    assert "latestLobbyProjection?.start_readiness" in js
    assert 'btn.textContent = startGameInFlight ? "Starting..." : "Start game"' in js
    assert "btn.disabled = !canStart || startGameInFlight" in js


def test_phase2_seat_admin_leave_close_and_conflict_wiring():
    js = read("app/static/js/phase2_lobby.js")
    auth_js = read("app/static/js/karak_auth.js")

    assert "function createSeatControls(player)" in js
    assert "/assign`" in js
    assert "/unassign`" in js
    assert "JSON.stringify({participant_id: participantId})" in js
    assert "controls.addEventListener(\"click\", ev =>" in js
    assert "ev.stopPropagation()" in js
    assert "already-owned seat" not in js
    assert "function leaveLobby()" in js
    assert 'gameApi("/leave")' in js
    assert "function closeLobby()" in js
    assert 'gameApi("/close")' in js
    assert "stopLobbyPolling()" in js
    assert "karakClearGameContext()" in js
    assert "reloadAuthoritativeLobby" in js
    assert "err.status === 409" in js
    assert "(?:leave|close)" in auth_js


def test_phase2_polling_closed_state_and_single_loop_contract():
    js = read("app/static/js/phase2_lobby.js")

    assert "lobbyPollInFlight" in js
    assert "lobbyPollStarted" in js
    assert "response.status === 204" in js
    assert "projection.revision < currentRevision" in js
    assert "stopLobbyPolling();" in js
    assert "The game was closed or your participant session is no longer valid." in js
    assert "LOBBY_POLL_INTERVAL_MS = 1000" in js


def test_asset_versioning_remains_on_modified_phase_assets():
    phase1_html = read("app/templates/phase1_bootstrap.html")
    join_html = read("app/templates/phase1_join.html")
    phase2_html = read("app/templates/phase2_lobby.html")

    assert "phase1_bootstrap.js?v={{ karak_asset_version }}" in phase1_html
    assert "karak_game_context.js?v={{ karak_asset_version }}" in phase1_html
    assert "karak_auth.js?v={{ karak_asset_version }}" in phase1_html
    assert "phase1_bootstrap.js?v={{ karak_asset_version }}" in join_html
    assert "karak_game_context.js?v={{ karak_asset_version }}" in join_html
    assert "karak_auth.js?v={{ karak_asset_version }}" in join_html
    assert "phase2_lobby.js?v={{ karak_asset_version }}" in phase2_html
    assert "phase2_lobby.css?v={{ karak_asset_version }}" in phase2_html
    assert "karak_auth.js?v={{ karak_asset_version }}" in phase2_html
    assert "{% if karak_include_shmc_auth_script %}" in phase2_html
    assert '<script src="/js/shmc_auth.js"></script>' in phase2_html

    frontend_router = read("app/routers/router_frontend.py")
    assert 'KARAK_ASSET_VERSION", "server-client-step3"' in frontend_router


def test_server_and_client_entry_pages_are_separate_and_share_only_join_panel():
    server_html = read("app/templates/phase1_bootstrap.html")
    client_html = read("app/templates/phase1_join.html")
    join_panel = read("app/templates/_phase1_join_panel.html")
    frontend_router = read("app/routers/router_frontend.py")

    assert "Start Hot-seat" in server_html
    assert "Create Multiplayer Lobby" in server_html
    assert '{% include "_phase1_join_panel.html" %}' in server_html
    assert '{% include "_phase1_join_panel.html" %}' in client_html
    assert "Start Hot-seat" not in client_html
    assert "Create Multiplayer Lobby" not in client_html
    assert "Join Multiplayer Lobby" in join_panel
    assert 'id="joinable-rooms"' in join_panel
    assert '"/server"' in frontend_router
    assert '"/join"' in frontend_router
    assert 'request.query_params.get("join")' in frontend_router
    assert "RedirectResponse(_join_path(legacy_room_code), status_code=307)" in frontend_router


def test_joinable_room_discovery_renders_safe_selectable_room_list():
    js = read("app/static/js/phase1_bootstrap.js")
    css = read("app/static/css/phases12.css")
    sessions_router = read("app/routers/router_game_sessions.py")

    assert 'gamesApi("/joinable")' in js
    assert "function refreshJoinableRooms()" in js
    assert "function renderJoinableRooms(rooms)" in js
    assert "selectJoinableRoom(room.room_code)" in js
    assert "room.room_name" in js
    assert "room.host_display_name" in js
    assert "room.participant_count" in js
    assert "ROOM_DISCOVERY_INTERVAL_MS" in js
    assert ".joinable-room" in css
    assert '"/joinable"' in sessions_router


def test_server_address_selection_and_external_server_navigation_contract():
    server_html = read("app/templates/phase1_bootstrap.html")
    phase1_js = read("app/static/js/phase1_bootstrap.js")
    phase2_js = read("app/static/js/phase2_lobby.js")

    assert 'id="advertised-origin"' in server_html
    assert 'id="external-server-address"' in server_html
    assert "advertised_origin," in phase1_js
    assert "function openExternalServer()" in phase1_js
    assert "new URL(withScheme)" in phase1_js
    assert '`${cleanPath}/join`' in phase1_js
    assert "latestLobbyProjection?.advertised_origin" in phase2_js


def test_server_client_routes_and_legacy_invitation_redirect():
    router = build_frontend_router()
    route_paths = {getattr(route, "path", None) for route in router.routes}
    assert {"/", "/server", "/join", "/phase1"} <= route_paths

    legacy_response = route_endpoint(router, "/phase1")(
        request_for("/phase1", b"join=ab+cd")
    )
    assert legacy_response.status_code == 307
    assert legacy_response.headers["location"] == "/join?room=ab+cd"


def test_legacy_invitation_redirect_respects_public_mount_path():
    router = build_frontend_router(public_base_path="/app/karak")
    response = route_endpoint(router, "/phase1")(
        request_for("/phase1", b"join=PSHKV4")
    )
    assert response.status_code == 307
    assert response.headers["location"] == "/app/karak/join?room=PSHKV4"


def test_remote_clients_are_routed_to_join_and_cannot_open_server_bootstrap():
    router = build_frontend_router(deployment_mode="trusted_lan")

    root_response = route_endpoint(router, "/")(
        request_for("/", client_host="10.3.77.106")
    )
    assert root_response.status_code == 307
    assert root_response.headers["location"] == "/join"

    phase1_response = route_endpoint(router, "/phase1")(
        request_for("/phase1", client_host="10.3.77.106")
    )
    assert phase1_response.status_code == 307
    assert phase1_response.headers["location"] == "/join"

    with pytest.raises(HTTPException) as forbidden:
        route_endpoint(router, "/server")(
            request_for("/server", client_host="10.3.77.106")
        )
    assert forbidden.value.status_code == 403
