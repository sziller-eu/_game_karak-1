"""The character editor: the rules for a custom hero, and that hero in a game."""

from itertools import combinations

import pytest
from fastapi.testclient import TestClient

from app.api import create_karak_app
from app.core.local_dev_auth import ensure_local_dev_jwt
from app.domain.character_catalog import CHARACTER_CLASSES, SKILL_CATALOG
from app.domain.character_editor import check_custom_skills
from app.engine import fight_sheet_builder as fsb
from app.services.lobby import LobbyService
from tests.test_fight_resequence import make_game

HEROES = [c for c in CHARACTER_CLASSES if c.get("selectable")]


def is_allowed(pair):
    try:
        check_custom_skills(pair)
    except ValueError:
        return False
    return True


ALLOWED = [list(pair) for pair in combinations(SKILL_CATALOG, 2) if is_allowed(list(pair))]


def test_one_fight_and_one_movement_skill_worth_three_points_at_most():
    assert len(ALLOWED) == 147                            # 7x7 each of 2+1, 1+2 and 1+1
    for pair in ALLOWED:
        assert {SKILL_CATALOG[s]["scope"] for s in pair} == {"combat", "move"}
        assert sum(SKILL_CATALOG[s]["value"] for s in pair) <= 3


def test_every_hero_of_the_game_follows_the_editor_rules():
    for hero in HEROES:
        assert is_allowed(hero["skills"]), hero["profession"]


@pytest.mark.parametrize("skills, reason", [
    (["skill_wrr_01", "skill_wiz_02"], "4 points"),          # 2 + 2
    (["skill_wrr_01", "skill_thi_01"], "at most 1 fight"),
    (["skill_wrr_02", "skill_thi_02"], "at most 1 movement"),
    (["skill_thi_01"], "exactly 2"),
    (["skill_thi_01", "skill_wrr_02", "skill_wlk_01"], "exactly 2"),
    (["skill_thi_01", "skill_thi_01"], "only be picked once"),
    (["skill_thi_01", "skill_nobody"], "Unknown skill"),
])
def test_a_pair_that_breaks_a_rule_is_refused_with_the_reason(skills, reason):
    with pytest.raises(ValueError, match=reason):
        check_custom_skills(skills)


def lobby_with_one_player():
    service = LobbyService()
    service.init_from_bootstrap({"phase": "lobby", "mode": "hotseat",
                                 "session_id": "s", "player_name": "Host"})
    service.add_player("Aderyn")
    return service


def offered(service):
    return [c["profession"] for c in service.get_character_catalog()]


def test_the_samurai_can_be_chosen_only_after_being_built():
    service = lobby_with_one_player()
    assert "samurai" not in offered(service)
    with pytest.raises(ValueError, match="Invalid profession"):
        service.assign_profession("p1", "samurai")

    service.set_custom_hero(["skill_wrr_02", "skill_thi_01"])
    service.assign_profession("p1", "samurai")

    assert "samurai" in offered(service)
    exported = service.export_game_setup()["players"][0]
    assert exported["skills"] == ["skill_thi_01", "skill_wrr_02"]          # fight skill first

    service.remove_custom_hero()
    assert "samurai" not in offered(service)
    assert service.get_state()["players"][0]["profession"] is None


@pytest.mark.parametrize("pair", ALLOWED, ids=lambda pair: "+".join(s[6:] for s in pair))
def test_every_allowed_samurai_can_start_and_fight(monkeypatch, pair):
    graph, me, tile = make_game("samurai", pair, hp=3)
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: 3)

    graph.build_skill_ui_for_player(me)
    graph.start_entity_fight_on_current_tile()
    graph.toss_current_fight()
    graph.resolve_current_fight()

    assert me.image_path.endswith("Samurai-large.png") and me.skills == set(pair)


def test_the_editor_over_the_api(monkeypatch):
    monkeypatch.setenv("KARAK_DEPLOYMENT_MODE", "standalone_local")
    monkeypatch.setenv("AUTH_JWT_ALGORITHM", "HS256")
    monkeypatch.setenv("AUTH_JWT_SECRET", "test-secret-for-the-character-editor")
    monkeypatch.setenv("AUTH_ISSUER", "shmc-local-dev")
    monkeypatch.setenv("AUTH_AUDIENCE", "shmc-api")
    monkeypatch.delenv("KARAK_LOCAL_DEV_JWT", raising=False)
    client = TestClient(create_karak_app(), client=("127.0.0.1", 50000))
    client.headers["Authorization"] = f"Bearer {ensure_local_dev_jwt()}"

    assert "Hero Editor" in client.get("/phase5").text

    game = client.post("/api/bootstrap/hotseat", json={"player_name": "Host"}).json()
    client.headers["X-Karak-Participant-Token"] = game["participant_token"]
    url = f"/api/games/{game['game_id']}/lobby/charactereditor"

    editor = client.get(url).json()
    assert len(editor["skills"]) == 28 and editor["custom_hero"] is None and editor["can_edit"]

    def post(path, body, revision):
        return client.post(url + path, json=body, headers={"X-Karak-Expected-Revision": str(revision)})

    refused = post("/save", {"skills": ["skill_wrr_01", "skill_wiz_02"]}, editor["revision"])
    assert refused.status_code == 400 and "4 points" in refused.json()["detail"]

    saved = post("/save", {"skills": ["skill_thi_01", "skill_wrr_02"]}, editor["revision"])
    assert saved.status_code == 200
    assert saved.json()["custom_hero"]["skills"] == ["skill_thi_01", "skill_wrr_02"]

    assert post("/remove", {}, editor["revision"]).status_code == 409         # stale revision
    assert post("/remove", {}, saved.json()["revision"]).json()["custom_hero"] is None


def test_the_custom_hero_comes_in_two_looks_one_at_a_time():
    service = lobby_with_one_player()
    pair = ["skill_thi_01", "skill_wrr_02"]
    service.set_custom_hero(pair)
    service.assign_profession("p1", "samurai")

    service.set_custom_hero(pair, "demonhuntress")

    assert "demonhuntress" in offered(service) and "samurai" not in offered(service)
    player = service.export_game_setup()["players"][0]              # keeps the custom hero
    assert player["profession"] == "demonhuntress" and player["skills"] == pair
    with pytest.raises(ValueError, match="Invalid profession"):
        service.assign_profession("p1", "samurai")
    with pytest.raises(ValueError, match="Unknown custom hero"):
        service.set_custom_hero(pair, "warrior")

    service.remove_custom_hero()
    assert service.get_state()["players"][0]["profession"] is None
