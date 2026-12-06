from __future__ import annotations

import re

import pytest
from jinja2 import Environment, FileSystemLoader

from app.api import create_karak_app
from app.core.deployment_config import (
    KarakDeploymentMode,
    load_deployment_config_from_env,
    normalize_deployment_mode,
    normalize_public_origin,
)


TEMPLATES = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)


CENTRAL_ENV = {
    "KARAK_DEPLOYMENT_MODE": "central_hosted",
    "KARAK_HOST": "127.0.0.1",
    "KARAK_PORT": "9001",
    "KARAK_WORKERS": "1",
    "KARAK_RELOAD": "false",
    "KARAK_TRUSTED_LAN": "false",
    "KARAK_ADVERTISED_ORIGIN": "https://games.example.com",
    "KARAK_SHMC_BROWSER_AUTH_ENABLED": "true",
    "KARAK_DEV_AUTH_HELPER_ENABLED": "false",
    "KARAK_LOCAL_DEV_GAME_DEBUG": "false",
    "AUTH_JWT_ALGORITHM": "RS256",
    "AUTH_ISSUER": "https://auth.example.com",
    "AUTH_AUDIENCE": "shmc-api",
}


def apply_central_env(monkeypatch, tmp_path, **overrides):
    key_path = tmp_path / "jwt_public.pem"
    key_path.write_text("public key placeholder", encoding="utf-8")
    values = {**CENTRAL_ENV, "AUTH_JWT_PUBLIC_KEY_PATH": str(key_path), **overrides}
    for key, value in values.items():
        monkeypatch.setenv(key, value)
    return values


def render_template(name: str, **context) -> str:
    values = {
        "karak_base_url": "/app/karak",
        "karak_static_url": "/app/karak/static",
        "karak_auth_login_url": "/app/auth/api/login",
        "karak_local_dev_jwt": "",
        "karak_dev_auth_helper_enabled": False,
        "karak_advertised_origin": "https://games.example.com",
        "karak_deployment_mode": "central_hosted",
        "karak_include_shmc_auth_script": True,
        "karak_asset_version": "test-version",
    }
    values.update(context)
    return TEMPLATES.get_template(name).render(**values)


def test_central_deployment_mode_validates_production_configuration(monkeypatch, tmp_path):
    apply_central_env(monkeypatch, tmp_path)

    config = load_deployment_config_from_env()

    assert config.mode is KarakDeploymentMode.CENTRAL_HOSTED
    assert config.host == "127.0.0.1"
    assert config.port == 9001
    assert config.workers == 1
    assert config.reload is False
    assert config.trusted_lan is False
    assert config.advertised_origin == "https://games.example.com"
    assert config.shmc_browser_auth_enabled is True
    assert config.dev_auth_helper_enabled is False
    assert config.local_dev_game_debug_enabled is False


@pytest.mark.parametrize(
    ("key", "value", "message"),
    [
        ("KARAK_ADVERTISED_ORIGIN", "https://games.example.com/app/karak", "origin only"),
        ("KARAK_ADVERTISED_ORIGIN", "http://games.example.com", "https"),
        ("KARAK_ADVERTISED_ORIGIN", "https://user:pass@games.example.com", "credentials"),
        ("KARAK_ADVERTISED_ORIGIN", "https://games.example.com?x=1", "origin only"),
        ("KARAK_ADVERTISED_ORIGIN", "https://127.0.0.1:9001", "public HTTPS origin"),
        ("KARAK_ADVERTISED_ORIGIN", "https://192.168.1.25:9001", "public HTTPS origin"),
        ("KARAK_WORKERS", "2", "must be 1"),
        ("KARAK_RELOAD", "true", "forbids KARAK_RELOAD"),
        ("KARAK_TRUSTED_LAN", "true", "not a substitute"),
        ("KARAK_DEV_AUTH_HELPER_ENABLED", "true", "forbids KARAK_DEV_AUTH_HELPER"),
        ("KARAK_LOCAL_DEV_GAME_DEBUG", "true", "forbids KARAK_LOCAL_DEV_GAME_DEBUG"),
        ("AUTH_JWT_ALGORITHM", "HS256", "production JWT verification"),
        ("AUTH_JWT_PUBLIC_KEY_PATH", "/does/not/exist.pem", "must point"),
        ("KARAK_SHMC_BROWSER_AUTH_ENABLED", "false", "requires KARAK_SHMC_BROWSER_AUTH_ENABLED"),
    ],
)
def test_central_deployment_rejects_unsafe_configuration(monkeypatch, tmp_path, key, value, message):
    apply_central_env(monkeypatch, tmp_path, **{key: value})

    with pytest.raises(ValueError, match=re.escape(message)):
        load_deployment_config_from_env()


def test_public_origin_semantics_are_origin_only():
    assert normalize_deployment_mode("central_hosted") is KarakDeploymentMode.CENTRAL_HOSTED
    assert normalize_public_origin("https://games.example.com/") == "https://games.example.com"
    assert normalize_public_origin("http://192.168.1.25:8001") == "http://192.168.1.25:8001"
    with pytest.raises(ValueError, match="origin only"):
        normalize_public_origin("https://games.example.com/app/karak", require_https=True, reject_local_private=True)


def test_mounted_phase_templates_use_one_prefix_and_central_auth_bootstrap():
    for template_name in [
        "phase1_bootstrap.html",
        "phase2_lobby.html",
        "phase3_game.html",
        "phase4_results.html",
    ]:
        html = render_template(template_name)
        assert 'window.KARAK_BASE_URL = "/app/karak";' in html
        assert 'window.KARAK_STATIC_URL = "/app/karak/static";' in html
        assert 'window.KARAK_DEPLOYMENT_MODE = "central_hosted";' in html
        assert '<script src="/js/shmc_auth.js"></script>' in html
        assert "/app/karak/static/" in html
        assert "/app/karak/app/karak" not in html
        assert 'window.KARAK_LOCAL_DEV_JWT' not in html


def test_join_links_use_https_origin_prefix_and_no_credentials():
    phase2_js = open("app/static/js/phase2_lobby.js", encoding="utf-8").read()
    build_join_block = phase2_js.split("function buildJoinUrl()", 1)[1].split("async function copyJoinUrl", 1)[0]

    assert "window.KARAK_ADVERTISED_ORIGIN" in build_join_block
    assert "window.KARAK_BASE_URL" in build_join_block
    assert "encodeURIComponent(roomCode)" in build_join_block
    assert "participant_token" not in build_join_block
    assert "Authorization" not in build_join_block


def test_frontend_api_paths_remain_same_origin_and_free_of_development_origins():
    active_sources = "\n".join(
        open(path, encoding="utf-8").read()
        for path in [
            "app/static/js/phase1_bootstrap.js",
            "app/static/js/phase2_lobby.js",
            "app/static/js/phase3_game.js",
            "app/static/js/phase4_results.js",
            "app/static/js/karak_game_context.js",
        ]
    )

    assert "karakPath" in active_sources
    assert "karakGameScopedApiPath" in active_sources
    assert "http://127.0.0.1" not in active_sources
    assert "http://localhost" not in active_sources
    assert "0.0.0.0" not in active_sources
    assert "192.168." not in active_sources


def test_central_auth_adapter_rejects_local_fallback_when_shmc_bootstrap_missing():
    auth_js = open("app/static/js/karak_auth.js", encoding="utf-8").read()

    assert "isCentralHostedMode" in auth_js
    assert "centralAuthBootstrapMissing" in auth_js
    assert "Central Karak authentication bootstrap is unavailable." in auth_js
    assert 'return "";' in auth_js


def test_mounted_central_app_exposes_safe_health_endpoint(monkeypatch, tmp_path):
    apply_central_env(monkeypatch, tmp_path)
    karak_app = create_karak_app(frontend_public_base_path="/app/karak")
    route = next(route for route in karak_app.routes if getattr(route, "path", None) == "/api/health")

    response = route.endpoint()

    assert response == {
        "status": "ok",
        "component": "karak",
        "state_model": "process_local",
    }
    assert all("game" not in str(value).lower() for value in response.values())
    assert all("token" not in str(value).lower() for value in response.values())


def test_mounted_central_phase_routes_and_static_asset_prefix(monkeypatch, tmp_path):
    apply_central_env(monkeypatch, tmp_path)
    karak_app = create_karak_app(frontend_public_base_path="/app/karak")
    route_paths = {getattr(route, "path", "") for route in karak_app.routes}
    phase1 = render_template("phase1_bootstrap.html")
    join = render_template("phase1_join.html")
    phase3 = render_template("phase3_game.html")

    assert "/server" in route_paths
    assert "/join" in route_paths
    assert "/phase1" in route_paths
    assert "/phase2" in route_paths
    assert "/phase3" in route_paths
    assert "/phase4" in route_paths
    assert "/api/health" in route_paths
    assert "/static/{path:path}" in route_paths
    assert 'window.KARAK_ADVERTISED_ORIGIN = "https://games.example.com";' in phase1
    assert 'window.KARAK_DEPLOYMENT_MODE = "central_hosted";' in phase1
    assert "/app/karak/static/js/phase1_bootstrap.js" in join
    assert "/app/karak/static/js/phase3_game.js" in phase3


def test_debug_and_dev_helper_fail_closed_for_central_and_host_debug_remains_denied(monkeypatch, tmp_path):
    apply_central_env(monkeypatch, tmp_path)
    projection_source = open("app/runtime/projections.py", encoding="utf-8").read()
    command_source = open("app/runtime/gameplay_commands.py", encoding="utf-8").read()
    frontend_source = open("app/static/js/phase3_game.js", encoding="utf-8").read()

    assert '"can_view_debug": False' in projection_source
    assert "Local development debug authority required." in command_source
    assert "KARAK_LOCAL_DEV_GAME_DEBUG" in command_source
    assert "/debug/insert_dungeon_actor" in frontend_source


def test_central_documentation_and_samples_define_proxy_and_one_worker_contract():
    docs = open("docs/central_hosted_deployment.adoc", encoding="utf-8").read()
    nginx = open("deploy/examples/nginx-mounted-prefix.conf", encoding="utf-8").read()
    service = open("deploy/examples/karak@.service", encoding="utf-8").read()

    assert "Karak mounted at /app/karak" in docs
    assert "KARAK_ADVERTISED_ORIGIN=https://<public-hostname>" in docs
    assert "proxy_pass http://127.0.0.1:<internal-port>/app/;" in docs
    assert "GET /app/karak/api/health" in docs
    assert "proxy_pass http://<instance-upstream-name><public-parent-prefix>/;" in nginx
    assert "proxy_set_header X-Forwarded-Proto $scheme;" in nginx
    assert "--workers 1" in service
    assert "--proxy-headers" in service
    assert "--forwarded-allow-ips=127.0.0.1" in service
