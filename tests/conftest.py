from __future__ import annotations

import site
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
VENV_SITE_PACKAGES = (
    PROJECT_ROOT
    / ".venv"
    / "lib"
    / f"python{sys.version_info.major}.{sys.version_info.minor}"
    / "site-packages"
)

if VENV_SITE_PACKAGES.is_dir():
    site.addsitedir(str(VENV_SITE_PACKAGES))
