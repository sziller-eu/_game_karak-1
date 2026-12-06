from __future__ import annotations

import argparse
import os
import sys

import uvicorn

from app.core.deployment_config import (
    CONFIG_FILE_ENV_VAR,
    LEGACY_CONFIG_FILE_ENV_VAR,
    KarakDeploymentConfig,
    load_config_file_values,
    load_deployment_config_from_env,
)
from app.version import get_package_version


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="karak-server",
        description="Start the packaged Karak standalone ASGI server.",
    )
    parser.add_argument("--config", help="Path to an explicit Karak instance .env file.")
    parser.add_argument("--host", help="Override KARAK_HOST for this process.")
    parser.add_argument("--port", type=int, help="Override KARAK_PORT for this process.")
    parser.add_argument("--instance-name", help="Override KARAK_INSTANCE_NAME for diagnostics.")
    parser.add_argument(
        "--check-config",
        action="store_true",
        help="Validate configuration and print safe diagnostics without starting the server.",
    )
    return parser


def _apply_cli_environment(args: argparse.Namespace) -> None:
    selected_config = args.config or os.getenv(CONFIG_FILE_ENV_VAR) or os.getenv(LEGACY_CONFIG_FILE_ENV_VAR)
    if selected_config:
        for key, value in load_config_file_values(selected_config).items():
            os.environ.setdefault(key, value)
    if args.config:
        os.environ[CONFIG_FILE_ENV_VAR] = args.config
    if args.host:
        os.environ["KARAK_HOST"] = args.host
    if args.port is not None:
        os.environ["KARAK_PORT"] = str(args.port)
    if args.instance_name:
        os.environ["KARAK_INSTANCE_NAME"] = args.instance_name


def _print_config_summary(config: KarakDeploymentConfig) -> None:
    print("Karak packaged server configuration", flush=True)
    print(f"  version  : {get_package_version()}", flush=True)
    print(f"  instance : {config.instance_name}", flush=True)
    print(f"  mode     : {config.mode.value}", flush=True)
    print(f"  bind     : {config.host}:{config.port}", flush=True)
    print(f"  workers  : {config.workers}", flush=True)
    print(f"  reload   : {str(config.reload).lower()}", flush=True)
    print(f"  base path: {config.public_base_path or '/'}", flush=True)
    print(f"  advertise: {config.advertised_origin or '(current browser origin fallback)'}", flush=True)
    print("  state    : process-local; games are lost on server restart", flush=True)


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)

    try:
        _apply_cli_environment(args)
        config = load_deployment_config_from_env()
    except ValueError as exc:
        print(f"Karak startup configuration error: {exc}", file=sys.stderr, flush=True)
        return 2

    _print_config_summary(config)
    if args.check_config:
        return 0

    uvicorn.run(
        "app.api:app",
        host=config.host,
        port=config.port,
        reload=config.reload,
        workers=config.workers,
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
