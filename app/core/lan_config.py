from __future__ import annotations

import ipaddress
import os
import socket
import struct
from dataclasses import dataclass
from urllib.parse import urlparse, urlunparse


TRUTHY_VALUES = {"1", "true", "yes", "on"}
IGNORED_INTERFACE_PREFIXES = ("lo", "docker", "br-", "veth", "virbr", "vmnet")


@dataclass(frozen=True)
class KarakServerConfig:
    host: str
    port: int
    trusted_lan: bool
    advertised_origin: str | None
    reload: bool
    workers: int

    @property
    def bind_url(self) -> str:
        return f"http://{self.host}:{self.port}"

    @property
    def browser_url(self) -> str:
        if self.advertised_origin:
            return self.advertised_origin
        if self.host == "0.0.0.0":
            return f"http://127.0.0.1:{self.port}"
        return self.bind_url


def env_flag(name: str, *, default: bool = False) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    return raw.strip().lower() in TRUTHY_VALUES


def parse_port(value: str | None, *, default: int = 8001) -> int:
    raw = str(value if value is not None else default).strip()
    try:
        port = int(raw)
    except ValueError as exc:
        raise ValueError(f"KARAK_PORT must be an integer, got {raw!r}.") from exc
    if port < 1 or port > 65535:
        raise ValueError("KARAK_PORT must be between 1 and 65535.")
    return port


def validate_bind_host(host: str | None) -> str:
    cleaned = str(host or "127.0.0.1").strip()
    if not cleaned:
        raise ValueError("KARAK_HOST must not be empty.")
    if "/" in cleaned or "://" in cleaned:
        raise ValueError("KARAK_HOST must be a host or IP address, not a URL.")
    return cleaned


def is_loopback_bind_host(host: str) -> bool:
    if host.lower() == "localhost":
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def is_local_client_host(host: str | None) -> bool:
    """Return whether an HTTP peer address belongs to this machine's loopback."""

    cleaned = str(host or "").strip().strip("[]")
    if not cleaned:
        return False
    if cleaned.casefold() == "localhost":
        return True
    try:
        return ipaddress.ip_address(cleaned.split("%", 1)[0]).is_loopback
    except ValueError:
        return False


def normalize_advertised_origin(value: str | None) -> str | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    parsed = urlparse(raw)
    if parsed.scheme not in {"http", "https"}:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must use http or https.")
    if not parsed.netloc or not parsed.hostname:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must include a host.")
    if parsed.username or parsed.password:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must not contain credentials.")
    if parsed.hostname == "0.0.0.0":
        raise ValueError("KARAK_ADVERTISED_ORIGIN must be browser-visible, not 0.0.0.0.")
    if parsed.path not in {"", "/"} or parsed.params or parsed.query or parsed.fragment:
        raise ValueError("KARAK_ADVERTISED_ORIGIN must contain only scheme, host, and optional port.")
    netloc = parsed.netloc.rstrip("/")
    return urlunparse((parsed.scheme, netloc, "", "", "", ""))


def _usable_lan_ipv4(value: str) -> bool:
    try:
        address = ipaddress.ip_address(value)
    except ValueError:
        return False
    return bool(
        address.version == 4
        and not address.is_loopback
        and not address.is_link_local
        and not address.is_multicast
        and not address.is_unspecified
        and not address.is_reserved
    )


def detect_lan_ipv4_addresses() -> list[str]:
    """Best-effort discovery of usable IPv4 addresses on active host interfaces."""

    candidates: set[str] = set()
    preferred_address: str | None = None

    try:
        import fcntl

        for _, interface_name in socket.if_nameindex():
            if interface_name.lower().startswith(IGNORED_INTERFACE_PREFIXES):
                continue
            try:
                probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            except OSError:
                continue
            try:
                packed_name = struct.pack("256s", interface_name[:15].encode("utf-8"))
                address = socket.inet_ntoa(fcntl.ioctl(probe.fileno(), 0x8915, packed_name)[20:24])
                if _usable_lan_ipv4(address):
                    candidates.add(address)
            except OSError:
                continue
            finally:
                probe.close()
    except (ImportError, OSError):
        pass

    try:
        for result in socket.getaddrinfo(socket.gethostname(), None, socket.AF_INET, socket.SOCK_STREAM):
            address = result[4][0]
            if _usable_lan_ipv4(address):
                candidates.add(address)
    except OSError:
        pass

    # This does not transmit traffic; connecting a UDP socket asks the OS which
    # local source address it would use for the default IPv4 route.
    route_probe: socket.socket | None = None
    try:
        route_probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        route_probe.connect(("192.0.2.1", 9))
        address = route_probe.getsockname()[0]
        if _usable_lan_ipv4(address):
            candidates.add(address)
            preferred_address = address
    except OSError:
        pass
    finally:
        if route_probe is not None:
            route_probe.close()

    ordered = sorted(candidates, key=lambda value: tuple(int(part) for part in value.split(".")))
    if preferred_address in ordered:
        ordered.remove(preferred_address)
        ordered.insert(0, preferred_address)
    return ordered


def build_advertised_origin_candidates(
    *,
    bind_host: str,
    port: int,
    configured_origin: str | None = None,
    include_detected: bool = True,
) -> list[str]:
    """Build browser-usable origins the server operator may advertise."""

    origins: list[str] = []
    normalized_configured = normalize_advertised_origin(configured_origin)

    cleaned_host = validate_bind_host(bind_host)
    addresses: list[str] = []
    if cleaned_host not in {"0.0.0.0", "::"} and not is_loopback_bind_host(cleaned_host):
        if _usable_lan_ipv4(cleaned_host):
            addresses.append(cleaned_host)
    elif include_detected:
        addresses.extend(detect_lan_ipv4_addresses())

    for address in addresses:
        origin = f"http://{address}:{port}"
        if origin not in origins:
            origins.append(origin)
    if normalized_configured and normalized_configured not in origins:
        origins.append(normalized_configured)
    return origins


def load_server_config_from_env() -> KarakServerConfig:
    host = validate_bind_host(os.getenv("KARAK_HOST", "127.0.0.1"))
    port = parse_port(os.getenv("KARAK_PORT"), default=8001)
    trusted_lan = env_flag("KARAK_TRUSTED_LAN", default=False)
    advertised_origin = normalize_advertised_origin(os.getenv("KARAK_ADVERTISED_ORIGIN"))
    reload = env_flag("KARAK_RELOAD", default=True)
    raw_workers = os.getenv("KARAK_WORKERS", "1").strip() or "1"
    try:
        workers = int(raw_workers)
    except ValueError as exc:
        raise ValueError(f"KARAK_WORKERS must be an integer, got {raw_workers!r}.") from exc

    if workers != 1:
        raise ValueError("KARAK_WORKERS must be 1 because game runtime state is process-local.")

    if not is_loopback_bind_host(host) and not trusted_lan:
        raise ValueError("Non-loopback KARAK_HOST requires KARAK_TRUSTED_LAN=true.")

    return KarakServerConfig(
        host=host,
        port=port,
        trusted_lan=trusted_lan,
        advertised_origin=advertised_origin,
        reload=reload,
        workers=workers,
    )
