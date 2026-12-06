from __future__ import annotations

import configparser
import io
import os
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

import pytest

try:
    import tomllib
except ModuleNotFoundError:  # pragma: no cover - Python < 3.11 fallback
    import tomli as tomllib


ROOT = Path(__file__).resolve().parents[1]
DIST = ROOT / "dist"


def _pyproject() -> dict:
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))


def _wheel_path() -> Path:
    wheels = sorted(DIST.glob("karak_game-*-py3-none-any.whl"))
    if not wheels:
        pytest.skip("Stage 4B.2b package artifacts have not been built yet.")
    return wheels[-1]


def _sdist_path() -> Path:
    sdists = sorted(DIST.glob("karak_game-*.tar.gz"))
    if not sdists:
        pytest.skip("Stage 4B.2b source distribution has not been built yet.")
    return sdists[-1]


def _wheel_names() -> set[str]:
    with zipfile.ZipFile(_wheel_path()) as archive:
        return set(archive.namelist())


def _sdist_names() -> set[str]:
    with tarfile.open(_sdist_path(), "r:gz") as archive:
        return set(archive.getnames())


def test_packaging_metadata_uses_one_pure_python_version_and_entrypoint():
    pyproject = _pyproject()
    project = pyproject["project"]

    assert project["name"] == "karak-game"
    assert project["version"] == "0.0.3"
    assert (ROOT / "app/version.py").read_text(encoding="utf-8").count('PACKAGE_NAME = "karak-game"') == 1
    assert project["requires-python"] == ">=3.10"
    assert project["scripts"]["karak-server"] == "app.cli:main"
    assert "shmc-auth-client==0.1.0" not in project["dependencies"]
    assert project["optional-dependencies"]["shmc"] == ["shmc-auth-client==0.1.0"]


def test_wheel_contains_runtime_resources_and_console_metadata():
    names = _wheel_names()

    required = {
        "app/templates/phase1_bootstrap.html",
        "app/templates/phase2_lobby.html",
        "app/templates/phase3_game.html",
        "app/static/js/phase3_game.js",
        "app/static/css/phase3_game.css",
        "app/static/favicon.ico",
        "app/static/media/hero-boards/Aderyn-medium.png",
        "app/static/media/tile-content/heal.png",
        "app/static/media/tiles/entrance.png",
        "app/content/base/entities.yaml",
        "karak_shmc/module.py",
        "karak_game-0.0.3.dist-info/entry_points.txt",
    }
    assert required <= names

    with zipfile.ZipFile(_wheel_path()) as archive:
        wheel_metadata = archive.read("karak_game-0.0.3.dist-info/WHEEL").decode("utf-8")
        entrypoints = archive.read("karak_game-0.0.3.dist-info/entry_points.txt").decode("utf-8")
    assert "Root-Is-Purelib: true" in wheel_metadata
    assert "Tag: py3-none-any" in wheel_metadata
    parser = configparser.ConfigParser()
    parser.read_string(entrypoints)
    assert parser["console_scripts"]["karak-server"] == "app.cli:main"


def test_wheel_excludes_machine_specific_and_development_artifacts():
    names = _wheel_names()
    forbidden_fragments = [
        ".git/",
        ".venv/",
        "__pycache__",
        ".pytest_cache",
        "tests/",
        "/originals/",
        "/old/",
        "/opt/",
        "/etc/systemd",
        "/etc/nginx",
        "/etc/letsencrypt",
    ]

    assert not any(name.endswith("~") for name in names)
    assert not any(name.endswith(".kra") for name in names)
    for fragment in forbidden_fragments:
        assert all(fragment not in name for name in names)


def test_source_distribution_can_rebuild_and_excludes_local_artifacts():
    names = _sdist_names()
    prefix = "karak_game-0.0.3/"

    required = {
        prefix + "pyproject.toml",
        prefix + "MANIFEST.in",
        prefix + "README.md",
        prefix + "app/api.py",
        prefix + "app/templates/phase3_game.html",
        prefix + "app/static/js/phase3_game.js",
        prefix + "config/karak.example.env",
        prefix + "deploy/examples/karak@.service",
        prefix + "docs/portable_deployment_configuration.adoc",
    }
    assert required <= names
    assert not any("/tests/" in name for name in names)
    assert not any(name.endswith("~") for name in names)
    assert not any(name.endswith(".kra") for name in names)
    assert not any("/originals/" in name or "/old/" in name for name in names)


def test_built_artifacts_do_not_embed_actual_instance_secrets_or_local_paths():
    suspicious_needles = [
        "BEGIN RSA",
        "BEGIN OPENSSH",
        "PRIVATE KEY",
        "X-Karak-Participant-Token:",
        "167.233.17.192",
        "karak.play.sziller.eu",
        "sziller-hetzner-01",
        "/home/sziller",
        "/opt/shmc-api",
    ]
    text_payload = io.StringIO()

    with zipfile.ZipFile(_wheel_path()) as archive:
        for info in archive.infolist():
            if info.file_size > 2_000_000 or not info.filename.endswith((".py", ".txt", ".html", ".js", ".css", ".env", ".adoc", ".toml", ".cfg")):
                continue
            text_payload.write(archive.read(info).decode("utf-8", errors="ignore"))

    with tarfile.open(_sdist_path(), "r:gz") as archive:
        for member in archive.getmembers():
            if member.size > 2_000_000 or not member.name.endswith((".py", ".txt", ".html", ".js", ".css", ".env", ".adoc", ".toml", ".cfg")):
                continue
            extracted = archive.extractfile(member)
            if extracted:
                text_payload.write(extracted.read().decode("utf-8", errors="ignore"))

    payload = text_payload.getvalue()
    for needle in suspicious_needles:
        assert needle not in payload


def test_config_template_is_packaged_but_instance_configs_are_not():
    names = _wheel_names()

    assert any(name.endswith("share/karak-game/config/karak.example.env") for name in names)
    assert any(name.endswith("share/karak-game/config/local-pc.example.env") for name in names)
    assert not any("config/instances/" in name for name in names)
    assert not any(name.endswith(".secret.env") or name.endswith(".local.env") for name in names)


def test_console_check_config_supports_external_config_file(tmp_path):
    config_file = tmp_path / "package-smoke.env"
    config_file.write_text(
        "\n".join(
            [
                "KARAK_INSTANCE_NAME=package-smoke",
                "KARAK_DEPLOYMENT_MODE=standalone_local",
                "KARAK_HOST=127.0.0.1",
                "KARAK_PORT=8119",
                "KARAK_WORKERS=1",
                "KARAK_PUBLIC_BASE_PATH=/games/karak",
            ]
        )
        + "\n",
        encoding="utf-8",
    )

    result = subprocess.run(
        [sys.executable, "-m", "app.cli", "--config", str(config_file), "--check-config"],
        cwd="/tmp",
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    assert result.returncode == 0
    assert "instance : package-smoke" in result.stdout
    assert "bind     : 127.0.0.1:8119" in result.stdout
    assert "base path: /games/karak" in result.stdout
    assert "process-local" in result.stdout
    assert "AUTH_JWT" not in result.stdout
    assert "SECRET" not in result.stdout


def test_console_reports_missing_external_config_without_secret_values(tmp_path):
    missing = tmp_path / "missing.env"

    result = subprocess.run(
        [sys.executable, "-m", "app.cli", "--config", str(missing), "--check-config"],
        cwd="/tmp",
        text=True,
        capture_output=True,
        check=False,
        env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
    )

    assert result.returncode == 2
    assert "KARAK_CONFIG_FILE does not exist" in result.stderr
    assert "AUTH_JWT" not in result.stderr
    assert "SECRET" not in result.stderr
