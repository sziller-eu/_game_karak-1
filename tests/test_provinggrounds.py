"""The proving grounds drives the real engine; these keep it honest and use it as a fuzzer."""
from __future__ import annotations

import threading

import pytest
from fastapi.testclient import TestClient

import app.engine.fight_sheet_builder as fsb
from app.core.deployment_config import provinggrounds_enabled
from app.core.local_dev_auth import ensure_local_dev_jwt
from app.karak_router_bundle import build_karak_router_bundle
from app.api import create_karak_app
from app.provinggrounds import arena, generate

WARLOCK_SACRIFICE = {
    "kind": "monster", "hero": {"profession": "warlock", "hp": 1}, "monster": {"id": "GiantRat"},
    "steps": [{"op": "toss", "dice": [2, 3]}, {"op": "skill", "id": "skill_wlk_01"}, {"op": "resolve"}],
}


def failed(result):
    return [(c["rule"], c["detail"]) for c in result["checks"] if c["status"] == "fail"]


def test_a_scenario_replays_on_the_engine_with_the_dice_given():
    result = arena.run(WARLOCK_SACRIFICE)

    assert result["error"] is None and result["finished"]
    assert result["outcome"] == "challenged_win"
    assert result["frames"][-1]["state"]["monster"]["id"] is None
    assert failed(result) == []
    assert arena.run(WARLOCK_SACRIFICE)["frames"] == result["frames"]


def test_chosen_dice_never_reach_a_game_running_beside_the_proving_grounds():
    elsewhere = []
    with arena.fixed_dice([1, 1]):
        other_game = threading.Thread(target=lambda: elsewhere.extend(fsb.roll_die() for _ in range(200)))
        other_game.start()
        other_game.join()
        mine = [fsb.roll_die(), fsb.roll_die()]

    assert mine == [1, 1]                      # the other thread used none of them
    assert len(set(elsewhere)) > 1             # and rolled freely
    assert fsb.DICE_SOURCE.get() is None


def test_a_step_the_engine_refuses_is_reported_not_raised():
    scenario = {**WARLOCK_SACRIFICE, "steps": [{"op": "resolve"}]}          # nothing rolled yet

    result = arena.run(scenario)

    assert result["error"]["op"] == "resolve"
    assert failed(result)


def test_a_rule_that_is_broken_is_reported(monkeypatch):
    # An engine that forgets to damage the monster must not get through the rules.
    monkeypatch.setattr(arena.DungeonGraph, "apply_damage_to_tile_entity",
                        lambda self, **kw: {"applied": True, "destroyed": False})

    result = arena.run(WARLOCK_SACRIFICE)

    assert any("monster dies" in rule for rule, _ in failed(result))


@pytest.mark.parametrize("locks", [{"kind": "monster"}, {"kind": "arena"},
                                   {"kind": "arena", "opponent": "warrior"},
                                   {"kind": "arena", "profession": "thief", "opponent": "alchemist"}])
def test_random_fights_follow_the_rules(locks):
    report = generate.batch(300, 11, locks)

    assert report["totals"]["fights"] == 300
    assert report["findings"] == {}
    assert all(row["finished"] for row in report["rows"])


def test_the_sweep_plays_every_roll():
    cells = generate.sweep(WARLOCK_SACRIFICE, "challenged")["cells"]

    assert [c["dice"] for c in cells] == [[a, b] for a in range(1, 7) for b in range(1, 7)]
    assert {c["verdict"] for c in cells} == {"won", "lost", "draw"}


# ---------------------------------------------------------------- inside the game app

def client_for(monkeypatch, *, host="127.0.0.1", mode="standalone_local"):
    monkeypatch.setenv("KARAK_DEPLOYMENT_MODE", mode)
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-secret-for-the-proving-grounds")
    monkeypatch.setenv("AUTH_ISSUER", "shmc-local-dev")
    monkeypatch.setenv("AUTH_AUDIENCE", "shmc-api")
    monkeypatch.delenv("KARAK_LOCAL_DEV_JWT", raising=False)
    client = TestClient(create_karak_app(), client=(host, 50000))
    token = ensure_local_dev_jwt()
    client.headers["Authorization"] = f"Bearer {token}"
    return client


def test_the_game_app_serves_the_page_and_runs_a_fight(monkeypatch):
    client = client_for(monkeypatch)

    assert client.get("/phase9").status_code == 200
    assert client.get("/api/provinggrounds/catalog").json()["heroes"]
    run = client.post("/api/provinggrounds/run", json={"scenario": WARLOCK_SACRIFICE})
    assert run.json()["finished"]
    bad = client.post("/api/provinggrounds/run", json={"scenario": {"hero": {"profession": "nobody"}}})
    assert bad.status_code == 400


@pytest.mark.parametrize("page", ["/phase1", "/join", "/phase2", "/phase3", "/phase4", "/phase5", "/phase9"])
def test_every_page_has_the_navigation_bar(monkeypatch, page):
    html = client_for(monkeypatch).get(page).text

    assert 'class="karak-nav"' in html
    for path in ("/phase1", "/phase2", "/phase3", "/phase4", "/phase5", "/phase9"):
        assert f'href="{path}"' in html


def test_other_machines_get_neither_the_page_nor_the_api_nor_the_link(monkeypatch):
    client = client_for(monkeypatch, host="10.3.77.106", mode="trusted_lan")

    assert client.get("/phase9").status_code == 403
    assert client.get("/api/provinggrounds/catalog").status_code == 403
    assert 'href="/phase9"' not in client.get("/join").text


@pytest.mark.parametrize("mode, mounted", [("standalone_local", True), ("trusted_lan", True),
                                           ("central_hosted", False)])
def test_a_central_host_does_not_have_the_proving_grounds_at_all(mode, mounted):
    paths = {route.path for route in build_karak_router_bundle(frontend_deployment_mode=mode).routes}

    assert ("/api/provinggrounds/run" in paths) is mounted
    assert provinggrounds_enabled(mode) is mounted          # the page and its link follow this
