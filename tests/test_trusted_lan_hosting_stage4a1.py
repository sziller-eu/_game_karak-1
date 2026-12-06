from __future__ import annotations

import os

import pytest
from fastapi import HTTPException
from jinja2 import Environment, FileSystemLoader

from app.core.lan_config import (
    build_advertised_origin_candidates,
    is_loopback_bind_host,
    load_server_config_from_env,
    normalize_advertised_origin,
    parse_port,
    validate_bind_host,
)
from app.karak_router_bundle import create_karak_service_container
from app.core.auth_dependencies import require_local_server_request
from app.routers.router_game_sessions import CreateGameRequest, build_game_sessions_router
from app.runtime import ParticipationMode
from app.runtime.gameplay_commands import GameplayAuthority, run_gameplay_command
from app.runtime.session import resolve_runtime_access


TEMPLATES = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)


def endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def render_template(name: str, **context) -> str:
    values = {
        "karak_base_url": "",
        "karak_static_url": "/static",
        "karak_auth_login_url": "/app/auth/api/login",
        "karak_local_dev_jwt": "local-dev-token",
        "karak_dev_auth_helper_enabled": True,
        "karak_advertised_origin": "",
        "karak_advertised_origin_candidates": (),
        "karak_include_shmc_auth_script": False,
        "karak_asset_version": "test-version",
    }
    values.update(context)
    return TEMPLATES.get_template(name).render(**values)


def test_host_port_and_trusted_lan_configuration(monkeypatch):
    monkeypatch.delenv("KARAK_HOST", raising=False)
    monkeypatch.delenv("KARAK_PORT", raising=False)
    monkeypatch.delenv("KARAK_TRUSTED_LAN", raising=False)
    monkeypatch.delenv("KARAK_ADVERTISED_ORIGIN", raising=False)
    monkeypatch.delenv("KARAK_WORKERS", raising=False)

    default_config = load_server_config_from_env()
    assert default_config.host == "127.0.0.1"
    assert default_config.port == 8001
    assert default_config.trusted_lan is False
    assert default_config.browser_url == "http://127.0.0.1:8001"

    monkeypatch.setenv("KARAK_HOST", "0.0.0.0")
    with pytest.raises(ValueError, match="KARAK_TRUSTED_LAN=true"):
        load_server_config_from_env()

    monkeypatch.setenv("KARAK_TRUSTED_LAN", "true")
    monkeypatch.setenv("KARAK_PORT", "9000")
    lan_config = load_server_config_from_env()
    assert lan_config.host == "0.0.0.0"
    assert lan_config.port == 9000
    assert lan_config.trusted_lan is True
    assert lan_config.browser_url == "http://127.0.0.1:9000"


def test_invalid_host_port_origin_and_worker_values_reject(monkeypatch):
    with pytest.raises(ValueError):
        validate_bind_host("http://0.0.0.0:8001")
    with pytest.raises(ValueError):
        parse_port("0")
    with pytest.raises(ValueError):
        parse_port("65536")
    with pytest.raises(ValueError):
        parse_port("abc")
    with pytest.raises(ValueError):
        normalize_advertised_origin("ftp://192.168.1.25:8001")
    with pytest.raises(ValueError):
        normalize_advertised_origin("http://user:pass@192.168.1.25:8001")
    with pytest.raises(ValueError):
        normalize_advertised_origin("http://0.0.0.0:8001")

    monkeypatch.setenv("KARAK_WORKERS", "2")
    with pytest.raises(ValueError, match="must be 1"):
        load_server_config_from_env()

    assert is_loopback_bind_host("127.0.0.1") is True
    assert is_loopback_bind_host("localhost") is True
    assert is_loopback_bind_host("0.0.0.0") is False


def test_advertised_origin_normalization_and_template_injection(monkeypatch):
    assert normalize_advertised_origin("http://192.168.1.25:8001/") == "http://192.168.1.25:8001"

    html = render_template(
        "phase2_lobby.html",
        karak_advertised_origin="http://192.168.1.25:8001",
    )
    assert 'window.KARAK_ADVERTISED_ORIGIN = "http://192.168.1.25:8001";' in html
    assert '<script src="/js/shmc_auth.js"></script>' not in html
    assert "window.KARAK_LOCAL_DEV_JWT" in html


def test_detected_lan_origins_are_selectable_and_configured_origin_remains_fallback(monkeypatch):
    monkeypatch.setattr(
        "app.core.lan_config.detect_lan_ipv4_addresses",
        lambda: ["10.3.77.27", "192.168.1.25"],
    )
    origins = build_advertised_origin_candidates(
        bind_host="0.0.0.0",
        port=8001,
        configured_origin="http://10.0.0.99:8001",
    )
    assert origins == [
        "http://10.3.77.27:8001",
        "http://192.168.1.25:8001",
        "http://10.0.0.99:8001",
    ]

    html = render_template(
        "phase1_bootstrap.html",
        karak_advertised_origin_candidates=origins,
    )
    assert 'id="advertised-origin"' in html
    assert "http://10.3.77.27:8001/join" in html
    assert "http://192.168.1.25:8001/join" in html


def test_multiplayer_host_may_select_only_a_detected_advertised_origin():
    services = create_karak_service_container()
    allowed_origin = "http://10.3.77.27:8001"
    router = build_game_sessions_router(
        services.runtime_registry,
        advertised_origin_candidates=(allowed_origin,),
    )
    create = endpoint(router, "/api/games")

    response = create(
        CreateGameRequest(
            participation_mode="multiplayer",
            display_name="Host",
            room_name="Family Game",
            advertised_origin=allowed_origin,
        )
    )
    runtime = services.runtime_registry.get(response["game_id"])
    assert response["advertised_origin"] == allowed_origin
    assert runtime.advertised_origin == allowed_origin

    with pytest.raises(HTTPException) as invalid:
        create(
            CreateGameRequest(
                participation_mode="multiplayer",
                display_name="Other",
                room_name="Other Game",
                advertised_origin="http://203.0.113.8:8001",
            )
        )
    assert invalid.value.status_code == 400
    assert "available addresses" in invalid.value.detail


def test_server_control_dependency_allows_loopback_and_rejects_lan_peer():
    from starlette.requests import Request

    def make_request(client_host: str) -> Request:
        return Request(
            {
                "type": "http",
                "method": "POST",
                "path": "/api/games",
                "root_path": "",
                "scheme": "http",
                "query_string": b"",
                "headers": [],
                "client": (client_host, 12345),
                "server": ("127.0.0.1", 8001),
            }
        )

    assert require_local_server_request(make_request("127.0.0.1")) is None
    assert require_local_server_request(make_request("::1")) is None
    with pytest.raises(HTTPException) as forbidden:
        require_local_server_request(make_request("10.3.77.106"))
    assert forbidden.value.status_code == 403
    assert "server machine" in forbidden.value.detail


def test_trusted_lan_creation_route_is_local_only_but_join_route_is_not():
    services = create_karak_service_container()
    router = build_game_sessions_router(
        services.runtime_registry,
        restrict_creation_to_local=True,
    )
    create_route = next(route for route in router.routes if route.path == "/api/games")
    join_route = next(route for route in router.routes if route.path == "/api/games/join")

    assert any(dep.dependency is require_local_server_request for dep in create_route.dependencies)
    assert all(dep.dependency is not require_local_server_request for dep in join_route.dependencies)


def test_shmc_script_is_conditional_for_mounted_or_shmc_mode(monkeypatch):
    router_source = open("app/routers/router_frontend.py", encoding="utf-8").read()
    html = render_template(
        "phase3_game.html",
        karak_base_url="/app/karak",
        karak_static_url="/app/karak/static",
        karak_include_shmc_auth_script=True,
    )

    assert "or bool(karak_base_url)" in router_source
    assert 'window.KARAK_BASE_URL = "/app/karak";' in html
    assert 'window.KARAK_STATIC_URL = "/app/karak/static";' in html
    assert '<script src="/js/shmc_auth.js"></script>' in html
    assert "/app/karak/static/js/phase3_game.js?v=test-version" in html


def test_join_url_uses_advertised_origin_and_keeps_same_origin_api_paths():
    phase2_js = open("app/static/js/phase2_lobby.js", encoding="utf-8").read()
    phase1_js = open("app/static/js/phase1_bootstrap.js", encoding="utf-8").read()
    phase3_js = open("app/static/js/phase3_game.js", encoding="utf-8").read()
    context_js = open("app/static/js/karak_game_context.js", encoding="utf-8").read()
    app_source = open("app/api.py", encoding="utf-8").read()

    build_join_block = phase2_js.split("function buildJoinUrl()", 1)[1].split("async function copyJoinUrl", 1)[0]
    assert "window.KARAK_ADVERTISED_ORIGIN" in build_join_block
    assert "advertisedOrigin || window.location.origin" in build_join_block
    assert "encodeURIComponent(roomCode)" in build_join_block
    assert "participant_token" not in build_join_block

    combined_frontend = "\n".join([phase1_js, phase2_js, phase3_js, context_js])
    assert "http://127.0.0.1" not in combined_frontend
    assert "http://localhost" not in combined_frontend
    assert "192.168." not in combined_frontend
    assert "karakGameScopedApiPath" in context_js
    assert "CORSMiddleware" not in app_source


def test_startup_diagnostics_and_documentation_cover_trusted_lan():
    run_api = open("RUN_API_karak.py", encoding="utf-8").read()
    script = open("scripts/start_karak_server.sh", encoding="utf-8").read()
    docs = open("docs/trusted_lan_hosting.adoc", encoding="utf-8").read()

    assert "trusted-LAN development hosting" in run_api
    assert "process-local; games are lost on server restart" in run_api
    assert "KARAK_ADVERTISED_ORIGIN" in script
    assert "Process-local runtime registry: use one server process and one worker." in script
    assert "KARAK_HOST=0.0.0.0" in docs
    assert "KARAK_TRUSTED_LAN=true" in docs
    assert "Do not expose this server" in docs


def test_trusted_lan_does_not_alter_participation_or_authority(monkeypatch):
    monkeypatch.setenv("KARAK_TRUSTED_LAN", "true")
    monkeypatch.setenv("KARAK_HOST", "0.0.0.0")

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

    assert runtime.participation_mode is ParticipationMode.MULTIPLAYER
    with pytest.raises(HTTPException):
        run_gameplay_command(
            access=access,
            expected_revision=runtime.revision,
            command_name="test.lan.mode.no_authority_change",
            authority=GameplayAuthority.ACTIVE_SEAT_OWNER,
            operation=lambda: {"changed": True},
        )
