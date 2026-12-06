from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version


PACKAGE_NAME = "karak-game"


def get_package_version() -> str:
    try:
        return version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "0+unknown"


__all__ = ["PACKAGE_NAME", "get_package_version"]
