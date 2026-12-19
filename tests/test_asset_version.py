"""Pages name their scripts by a version that changes when the files do."""

import os
import re
from pathlib import Path

from fastapi.testclient import TestClient

from app.api import create_karak_app

SCRIPT = Path(__file__).resolve().parents[1] / "app/static/js/phase5_charactereditor.js"


def version_on_the_page():
    page = TestClient(create_karak_app(), client=("127.0.0.1", 50000)).get("/phase5").text
    return re.search(r"phase5_charactereditor\.js\?v=([^\"]+)", page).group(1)


def test_the_version_changes_when_a_script_changes(monkeypatch):
    monkeypatch.delenv("KARAK_ASSET_VERSION", raising=False)
    before = version_on_the_page()
    times = SCRIPT.stat()
    try:
        os.utime(SCRIPT, (times.st_atime, int(before.rsplit("-", 1)[1]) + 60))
        assert version_on_the_page() != before
    finally:
        os.utime(SCRIPT, ns=(times.st_atime_ns, times.st_mtime_ns))


def test_a_version_set_in_the_environment_is_used_as_it_is(monkeypatch):
    monkeypatch.setenv("KARAK_ASSET_VERSION", "release-7")
    assert version_on_the_page() == "release-7"
