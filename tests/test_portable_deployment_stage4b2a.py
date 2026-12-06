from __future__ import annotations

import os
from pathlib import Path

import pytest
from jinja2 import Environment, FileSystemLoader

from app.core.deployment_config import (
    KarakDeploymentMode,
    load_config_file_values,
    load_deployment_config_from_env,
    normalize_public_base_path,
    normalize_public_origin,
)
from app.karak_router_bundle import create_karak_service_container
from app.routers.router_game_sessions import CreateGameRequest, build_game_sessions_router
from app.runtime.registry import generate_room_code


TEMPLATES = Environment(loader=FileSystemLoader("app/templates"), autoescape=True)


def write_env(path: Path, content: str) -> Path:
    path.write_text(content.strip() + "\n", encoding="utf-8")
    return path


def route_endpoint(router, path: str, method: str = "POST"):
    for route in router.routes:
        if getattr(route, "path", None) == path and method in getattr(route, "methods", set()):
            return route.endpoint
    raise AssertionError(f"Route not found: {method} {path}")


def render_phase2(*, base: str, origin: str) -> str:
    return TEMPLATES.get_template("phase2_lobby.html").render(
        karak_base_url=base,
        karak_static_url=f"{base}/static" if base else "/static",
        karak_auth_login_url="/app/auth/api/login",
        karak_local_dev_jwt="",
        karak_dev_auth_helper_enabled=False,
        karak_advertised_origin=origin,
        karak_deployment_mode="standalone_local",
        karak_include_shmc_auth_script=bool(base),
        karak_asset_version="test-version",
    )


def test_selected_config_file_missing_and_malformed_fail_clearly(monkeypatch, tmp_path):
    monkeypatch.setenv("KARAK_CONFIG_FILE", str(tmp_path / "missing.env"))
    with pytest.raises(ValueError, match="KARAK_CONFIG_FILE does not exist"):
        load_deployment_config_from_env()

    bad = write_env(tmp_path / "bad.env", "KARAK_PORT")
    monkeypatch.setenv("KARAK_CONFIG_FILE", str(bad))
    with pytest.raises(ValueError, match="Malformed config line"):
        load_deployment_config_from_env()


def test_config_precedence_file_env_and_explicit_overrides(monkeypatch, tmp_path):
    config_file = write_env(
        tmp_path / "instance.env",
        """
        KARAK_INSTANCE_NAME=file-instance
        KARAK_PORT=8011
        KARAK_PUBLIC_BASE_PATH=/karak
        """,
    )
    monkeypatch.setenv("KARAK_CONFIG_FILE", str(config_file))
    monkeypatch.setenv("KARAK_PORT", "8012")

    config = load_deployment_config_from_env(explicit_overrides={"KARAK_PORT": "8013"})

    assert config.instance_name == "file-instance"
    assert config.port == 8013
    assert config.public_base_path == "/karak"


def test_example_configuration_and_profiles_are_present_and_comment_rich():
    example = Path("config/karak.example.env").read_text(encoding="utf-8")
    profile_paths = sorted(Path("config/profiles").glob("*.example.env"))

    assert "KARAK_INSTANCE_NAME" in example
    assert "KARAK_CONFIG_FILE" in example
    assert example.count("#") >= 30
    assert "BEGIN PRIVATE KEY" not in example
    assert "167.233.17.192" not in example
    assert "karak.play.sziller.eu" not in example
    assert {path.name for path in profile_paths} == {
        "central-hosted.example.env",
        "local-pc.example.env",
        "media-center.example.env",
        "trusted-lan.example.env",
    }


def test_deployment_profiles_validate(monkeypatch, tmp_path):
    for profile in [
        "config/profiles/local-pc.example.env",
        "config/profiles/trusted-lan.example.env",
        "config/profiles/media-center.example.env",
    ]:
        monkeypatch.setenv("KARAK_CONFIG_FILE", profile)
        config = load_deployment_config_from_env()
        assert config.workers == 1
        assert config.mode in {KarakDeploymentMode.STANDALONE_LOCAL, KarakDeploymentMode.TRUSTED_LAN}

    key_path = tmp_path / "public.pem"
    key_path.write_text("public key placeholder", encoding="utf-8")
    monkeypatch.setenv("KARAK_CONFIG_FILE", "config/profiles/central-hosted.example.env")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY_PATH", str(key_path))
    central = load_deployment_config_from_env()
    assert central.mode is KarakDeploymentMode.CENTRAL_HOSTED
    assert central.advertised_origin == "https://games.example.com"
    assert central.public_base_path == "/app/karak"


def test_invalid_cross_profile_combinations_reject(monkeypatch, tmp_path):
    key_path = tmp_path / "public.pem"
    key_path.write_text("public key placeholder", encoding="utf-8")
    base = {
        "KARAK_DEPLOYMENT_MODE": "central_hosted",
        "KARAK_HOST": "127.0.0.1",
        "KARAK_PORT": "8021",
        "KARAK_WORKERS": "1",
        "KARAK_RELOAD": "false",
        "KARAK_ADVERTISED_ORIGIN": "https://games.example.com",
        "KARAK_SHMC_BROWSER_AUTH_ENABLED": "true",
        "AUTH_JWT_ALGORITHM": "RS256",
        "AUTH_JWT_PUBLIC_KEY_PATH": str(key_path),
        "AUTH_JWT_ISSUER": "https://auth.example.com",
        "AUTH_JWT_AUDIENCE": "shmc-api",
    }
    with pytest.raises(ValueError, match="forbids KARAK_RELOAD"):
        load_deployment_config_from_env(explicit_overrides={**base, "KARAK_RELOAD": "true"})
    with pytest.raises(ValueError, match="production JWT verification"):
        load_deployment_config_from_env(explicit_overrides={**base, "AUTH_JWT_ALGORITHM": "HS256"})
    with pytest.raises(ValueError, match="public HTTPS origin"):
        load_deployment_config_from_env(explicit_overrides={**base, "KARAK_ADVERTISED_ORIGIN": "https://127.0.0.1:8021"})


def test_prefix_and_origin_are_portable_and_separate():
    assert normalize_public_base_path("") == ""
    assert normalize_public_base_path("/") == ""
    assert normalize_public_base_path("karak") == "/karak"
    assert normalize_public_base_path("/games/karak/") == "/games/karak"
    assert normalize_public_origin("https://test-games.example.net:8443/") == "https://test-games.example.net:8443"
    with pytest.raises(ValueError, match="origin only"):
        normalize_public_origin("https://games.example.com/app/karak")

    for prefix in ["", "/karak", "/games/karak", "/app/karak"]:
        html = render_phase2(base=prefix, origin="https://games.example.com")
        assert f'window.KARAK_BASE_URL = "{prefix}";' in html
        assert f'window.KARAK_ADVERTISED_ORIGIN = "https://games.example.com";' in html
        assert f"{prefix}/static/js/phase2_lobby.js?v=test-version" in html if prefix else "/static/js/phase2_lobby.js?v=test-version" in html


def test_multiple_instances_use_same_package_but_isolated_config_and_registry(monkeypatch, tmp_path):
    config_a = write_env(
        tmp_path / "a.env",
        "KARAK_INSTANCE_NAME=local-a\nKARAK_PORT=8011\nKARAK_ADVERTISED_ORIGIN=https://a.example.com\n",
    )
    config_b = write_env(
        tmp_path / "b.env",
        "KARAK_INSTANCE_NAME=local-b\nKARAK_PORT=8012\nKARAK_ADVERTISED_ORIGIN=https://b.example.com\n",
    )
    monkeypatch.setenv("KARAK_CONFIG_FILE", str(config_a))
    instance_a = load_deployment_config_from_env()
    monkeypatch.setenv("KARAK_CONFIG_FILE", str(config_b))
    instance_b = load_deployment_config_from_env()

    assert instance_a.port == 8011
    assert instance_b.port == 8012
    assert instance_a.instance_name == "local-a"
    assert instance_b.instance_name == "local-b"
    assert instance_a.advertised_origin == "https://a.example.com"
    assert instance_b.advertised_origin == "https://b.example.com"

    services_a = create_karak_service_container()
    services_b = create_karak_service_container()
    create_a = route_endpoint(build_game_sessions_router(services_a.runtime_registry), "/api/games")
    response_a = create_a(CreateGameRequest(participation_mode="hotseat", display_name="A"))

    assert services_a.runtime_registry.exists(response_a["game_id"])
    assert not services_b.runtime_registry.exists(response_a["game_id"])


def test_auth_profiles_remain_separate_and_participant_credentials_are_independent(monkeypatch, tmp_path):
    monkeypatch.setenv("KARAK_CONFIG_FILE", "config/profiles/local-pc.example.env")
    local = load_deployment_config_from_env()
    assert local.shmc_browser_auth_enabled is False

    key_path = tmp_path / "public.pem"
    key_path.write_text("public key placeholder", encoding="utf-8")
    monkeypatch.setenv("KARAK_CONFIG_FILE", "config/profiles/central-hosted.example.env")
    monkeypatch.setenv("AUTH_JWT_PUBLIC_KEY_PATH", str(key_path))
    central = load_deployment_config_from_env()
    assert central.shmc_browser_auth_enabled is True
    assert central.auth_issuer == "https://auth.example.com"

    context_js = Path("app/static/js/karak_game_context.js").read_text(encoding="utf-8")
    auth_js = Path("app/static/js/karak_auth.js").read_text(encoding="utf-8")
    assert "X-Karak-Participant-Token" in context_js
    assert "Authorization" in auth_js


def test_deployment_templates_are_placeholder_based_and_multi_instance_ready():
    service = Path("deploy/examples/karak@.service").read_text(encoding="utf-8")
    dedicated = Path("deploy/examples/nginx-dedicated-host.conf").read_text(encoding="utf-8")
    mounted = Path("deploy/examples/nginx-mounted-prefix.conf").read_text(encoding="utf-8")

    assert "EnvironmentFile=<instance-env-dir>/%i.env" in service
    assert "--workers 1" in service
    assert "User=sziller" not in service
    assert "/opt/" not in service
    assert "167.233.17.192" not in dedicated + mounted
    assert "<public-hostname>" in dedicated
    assert "<public-base-path>" in mounted
    assert "proxy_pass http://<instance-upstream-name><public-parent-prefix>/;" in mounted


def test_active_source_has_no_mandatory_machine_specific_runtime_constants():
    active_paths = [
        *Path("app").rglob("*.py"),
        *Path("app/static/js").rglob("*.js"),
        *Path("app/templates").rglob("*.html"),
        Path("RUN_API_karak.py"),
    ]
    combined = "\n".join(path.read_text(encoding="utf-8") for path in active_paths if path.is_file())
    forbidden = [
        "sziller-hetzner-01",
        "167.233.17.192",
        "karak.play.sziller.eu",
        "/opt/shmc-api",
        "/opt/shmc-apps",
        "/etc/systemd",
        "/etc/nginx",
        "/etc/letsencrypt",
        "localhost:8000",
        "127.0.0.1:8000",
        "shmc-api.service",
    ]
    for value in forbidden:
        assert value not in combined


def test_runtime_serving_does_not_require_node_or_x86_specific_binary():
    requirements = Path("requirements.txt").read_text(encoding="utf-8")
    pyproject = Path("pyproject.toml").read_text(encoding="utf-8")
    docs = Path("docs/portable_deployment_configuration.adoc").read_text(encoding="utf-8")

    assert "node" not in requirements.lower()
    assert "x86_64" not in pyproject.lower()
    assert "Node is required for development syntax checks, not for normal server runtime." in docs


def test_room_code_generation_is_instance_local_not_host_derived(monkeypatch):
    monkeypatch.setenv("KARAK_INSTANCE_NAME", "portable-test")
    code = generate_room_code()
    assert "portable-test" not in code
    assert len(code) == 6


def test_config_file_parser_accepts_export_and_rejects_bad_keys(tmp_path):
    good = write_env(tmp_path / "good.env", "export KARAK_PORT=8015")
    assert load_config_file_values(str(good))["KARAK_PORT"] == "8015"
    bad = write_env(tmp_path / "bad-key.env", "1BAD=value")
    with pytest.raises(ValueError, match="Malformed config key"):
        load_config_file_values(str(bad))


def test_no_remote_operation_commands_are_part_of_local_stage_materials():
    stage_docs = "\n".join(
        path.read_text(encoding="utf-8")
        for path in [
            Path("docs/portable_deployment_configuration.adoc"),
            Path("config/karak.example.env"),
        ]
    )
    assert "ssh -i" not in stage_docs
    assert "scp " not in stage_docs
    assert "certbot" not in stage_docs
