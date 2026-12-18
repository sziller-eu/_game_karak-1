from __future__ import annotations

import ipaddress
import os
from dataclasses import dataclass
from enum import Enum
from pathlib import Path
from urllib.parse import urlparse, urlunparse

from app.core.lan_config import is_loopback_bind_host, parse_port, validate_bind_host


DEFAULT_INSTANCE_NAME = "karak-local"
DEFAULT_PUBLIC_BASE_PATH = ""
CONFIG_FILE_ENV_VAR = "KARAK_CONFIG_FILE"
LEGACY_CONFIG_FILE_ENV_VAR = "KARAK_ENV_PATH"


class KarakDeploymentMode(str, Enum):
    STANDALONE_LOCAL = "standalone_local"
    TRUSTED_LAN = "trusted_lan"
    CENTRAL_HOSTED = "central_hosted"


@dataclass(frozen=True)
class KarakDeploymentConfig:
    instance_name: str
    mode: KarakDeploymentMode
    host: str
    port: int
    workers: int
    reload: bool
    trusted_lan: bool
    advertised_origin: str | None
    shmc_browser_auth_enabled: bool
    dev_auth_helper_enabled: bool
    local_dev_game_debug_enabled: bool
    auth_jwt_algorithm: str
    auth_jwt_public_key_path: str | None
    auth_issuer: str | None
    auth_audience: str | None
    public_base_path: str

    @property
    def bind_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def browser_url(self) -> str:
        base = self.advertised_origin
        if not base:
            if self.host == "0.0.0.0":
                base = f"http://127.0.0.1:{self.port}"
            else:
                base = self.bind_url
        return f"{base}{self.public_base_path}"


def normalize_deployment_mode(value: str | None) -> KarakDeploymentMode:
    raw = str(value or KarakDeploymentMode.STANDALONE_LOCAL.value).strip().lower()
    try:
        return KarakDeploymentMode(raw)
    except ValueError as exc:
        accepted = ", ".join(item.value for item in KarakDeploymentMode)
        raise ValueError(f"KARAK_DEPLOYMENT_MODE must be one of: {accepted}.") from exc


def provinggrounds_enabled(mode: str | None = None) -> bool:
    """The proving grounds is a single-user tool: never offered on a central host."""
    selected = normalize_deployment_mode(mode or os.getenv("KARAK_DEPLOYMENT_MODE"))
    return selected != KarakDeploymentMode.CENTRAL_HOSTED


def normalize_instance_name(value: str | None) -> str:
    cleaned = str(value or DEFAULT_INSTANCE_NAME).strip()
    if not cleaned:
        raise ValueError("KARAK_INSTANCE_NAME must not be empty when configured.")
    return cleaned


def normalize_public_base_path(path: str | None) -> str:
    raw = str(path or "").strip()
    if not raw or raw == "/":
        return ""
    if "://" in raw or "?" in raw or "#" in raw:
        raise ValueError("KARAK_PUBLIC_BASE_PATH must be a URL path such as /karak, not a full URL.")
    return "/" + raw.strip("/")


def normalize_public_origin(
    value: str | None,
    *,
    require_https: bool = False,
    reject_local_private: bool = False,
) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must use http or https.")
    if require_https and parsed.scheme != "https":
        raise ValueError("central_hosted requires KARAK_ADVERTISED_ORIGIN to use https.")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must include a host.")
    if parsed.username or parsed.password:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must not contain credentials.")
    if parsed.path not in {"", "/"} or parsed.params or parsed.query or parsed.fragment:
        raise ValueError("KARAK_ADVERTISED_ORIGIN is an origin only; do not include a mount prefix, query, or fragment.")
    if reject_local_private and _is_disallowed_central_public_host(parsed.hostname):
        raise ValueError("central_hosted requires a public HTTPS origin, not localhost, loopback, 0.0.0.0, or private LAN.")
    return urlunparse((parsed.scheme, parsed.netloc.rstrip("/"), "", "", "", ""))


def load_config_file_values(path: str | None) -> dict[str, str]:
    raw_path = str(path or "").strip()
    if not raw_path:
        return {}
    config_path = Path(raw_path).expanduser()
    if not config_path.is_absolute():
        config_path = Path.cwd() / config_path
    if not config_path.is_file():
        raise ValueError(f"KARAK_CONFIG_FILE does not exist: {config_path}")

    values: dict[str, str] = {}
    for lineno, raw_line in enumerate(config_path.read_text(encoding="utf-8").splitlines(), start=1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export "):
            line = line[len("export "):].strip()
        if "=" not in line:
            raise ValueError(f"Malformed config line {lineno} in {config_path}: expected KEY=VALUE.")
        key, value = line.split("=", 1)
        key = key.strip()
        if not key or not key.replace("_", "").isalnum() or not key[0].isalpha():
            raise ValueError(f"Malformed config key {key!r} on line {lineno} in {config_path}.")
        values[key] = value.strip().strip("\"'")
    return values


def load_deployment_config_from_env(*, explicit_overrides: dict[str, str] | None = None) -> KarakDeploymentConfig:
    values = _merged_config_values(explicit_overrides=explicit_overrides)
    mode = normalize_deployment_mode(values.get("KARAK_DEPLOYMENT_MODE"))
    central = mode is KarakDeploymentMode.CENTRAL_HOSTED
    host = validate_bind_host(values.get("KARAK_HOST", "127.0.0.1"))
    port = parse_port(values.get("KARAK_PORT"), default=8001)
    workers = _parse_workers(values.get("KARAK_WORKERS", "1"))
    reload = _bool_config_value(values.get("KARAK_RELOAD"), default=False)
    trusted_lan = _bool_config_value(values.get("KARAK_TRUSTED_LAN"), default=False)
    advertised_origin = normalize_public_origin(
        values.get("KARAK_ADVERTISED_ORIGIN"),
        require_https=central,
        reject_local_private=central,
    )
    config = KarakDeploymentConfig(
        instance_name=normalize_instance_name(values.get("KARAK_INSTANCE_NAME")),
        mode=mode,
        host=host,
        port=port,
        workers=workers,
        reload=reload,
        trusted_lan=trusted_lan,
        advertised_origin=advertised_origin,
        shmc_browser_auth_enabled=_bool_config_value(values.get("KARAK_SHMC_BROWSER_AUTH_ENABLED"), default=False),
        dev_auth_helper_enabled=_bool_config_value(values.get("KARAK_DEV_AUTH_HELPER_ENABLED"), default=False),
        local_dev_game_debug_enabled=_bool_config_value(values.get("KARAK_LOCAL_DEV_GAME_DEBUG"), default=False),
        auth_jwt_algorithm=(values.get("AUTH_JWT_ALGORITHM") or "").strip().upper(),
        auth_jwt_public_key_path=_clean_optional(values.get("AUTH_JWT_PUBLIC_KEY_PATH")),
        auth_issuer=_clean_optional(values.get("AUTH_ISSUER") or values.get("AUTH_JWT_ISSUER")),
        auth_audience=_clean_optional(values.get("AUTH_AUDIENCE") or values.get("AUTH_JWT_AUDIENCE")),
        public_base_path=normalize_public_base_path(values.get("KARAK_PUBLIC_BASE_PATH")),
    )
    validate_deployment_config(config)
    return config


def validate_deployment_config(config: KarakDeploymentConfig) -> None:
    if config.workers != 1:
        raise ValueError("KARAK_WORKERS must be 1 because game runtime state is process-local.")

    if config.mode is KarakDeploymentMode.CENTRAL_HOSTED:
        _validate_central_hosted(config)
        return

    if not is_loopback_bind_host(config.host) and not config.trusted_lan:
        raise ValueError("Non-loopback KARAK_HOST requires KARAK_TRUSTED_LAN=true.")


def _validate_central_hosted(config: KarakDeploymentConfig) -> None:
    if not is_loopback_bind_host(config.host):
        raise ValueError("central_hosted must bind Karak/SHMC upstream to loopback or another internal-only interface.")
    if config.trusted_lan:
        raise ValueError("KARAK_TRUSTED_LAN is not a substitute for central_hosted deployment mode.")
    if config.reload:
        raise ValueError("central_hosted forbids KARAK_RELOAD=true.")
    if not config.advertised_origin:
        raise ValueError("central_hosted requires KARAK_ADVERTISED_ORIGIN=https://public-host.")
    if not config.shmc_browser_auth_enabled:
        raise ValueError("central_hosted requires KARAK_SHMC_BROWSER_AUTH_ENABLED=true.")
    if config.dev_auth_helper_enabled:
        raise ValueError("central_hosted forbids KARAK_DEV_AUTH_HELPER_ENABLED=true.")
    if config.local_dev_game_debug_enabled:
        raise ValueError("central_hosted forbids KARAK_LOCAL_DEV_GAME_DEBUG=true.")
    if config.auth_jwt_algorithm in {"", "HS256"}:
        raise ValueError("central_hosted requires production JWT verification, not HS256 local development auth.")
    if not config.auth_jwt_public_key_path:
        raise ValueError("central_hosted requires AUTH_JWT_PUBLIC_KEY_PATH.")
    if not Path(config.auth_jwt_public_key_path).expanduser().is_file():
        raise ValueError("central_hosted AUTH_JWT_PUBLIC_KEY_PATH must point to an existing public key file.")
    if not config.auth_issuer:
        raise ValueError("central_hosted requires AUTH_ISSUER or AUTH_JWT_ISSUER.")
    if not config.auth_audience:
        raise ValueError("central_hosted requires AUTH_AUDIENCE or AUTH_JWT_AUDIENCE.")


def _parse_workers(value: str | None) -> int:
    raw = str(value or "1").strip() or "1"
    try:
        return int(raw)
    except ValueError as exc:
        raise ValueError(f"KARAK_WORKERS must be an integer, got {raw!r}.") from exc


def _clean_optional(value: str | None) -> str | None:
    cleaned = str(value or "").strip()
    return cleaned or None


def _merged_config_values(*, explicit_overrides: dict[str, str] | None) -> dict[str, str]:
    values: dict[str, str] = {}
    config_file = os.getenv(CONFIG_FILE_ENV_VAR)
    if config_file:
        values.update(load_config_file_values(config_file))
    elif os.getenv(LEGACY_CONFIG_FILE_ENV_VAR):
        values.update(load_config_file_values(os.getenv(LEGACY_CONFIG_FILE_ENV_VAR)))
    values.update({key: value for key, value in os.environ.items() if key.startswith("KARAK_") or key.startswith("AUTH_")})
    if explicit_overrides:
        values.update({key: str(value) for key, value in explicit_overrides.items()})
    return values


def _bool_config_value(value: str | None, *, default: bool = False) -> bool:
    if value is None:
        return default
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def _is_disallowed_central_public_host(hostname: str) -> bool:
    lowered = hostname.strip().lower()
    if lowered in {"localhost", "0.0.0.0"}:
        return True
    try:
        ip = ipaddress.ip_address(lowered)
    except ValueError:
        return False
    return ip.is_loopback or ip.is_private or ip.is_link_local or ip.is_unspecified
