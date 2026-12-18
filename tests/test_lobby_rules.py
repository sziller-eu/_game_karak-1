"""The lobby changes game rules only; fundamental settings come from core/config.py."""

import pytest

from app.core.config import GENERAL, PLAYER_FEATURES, SKILL_RULES, TURN_RULES
from app.engine import fight_sheet_builder as fsb
from app.engine.actions.runtime_actions import CommitFightRoleFreeAction
from app.services.lobby import LobbyService
from tests.test_fight_resequence import make_game


def lobby():
    service = LobbyService()
    service.init_from_bootstrap({"phase": "lobby", "mode": "hotseat",
                                 "session_id": "s", "player_name": "Host"})
    return service


def rules(service):
    return service.get_runtime_config()


def test_the_lobby_offers_game_rules_only():
    offered = rules(lobby())

    assert set(offered) == {"GENERAL", "SKILL_RULES"}
    assert set(offered["GENERAL"]) == {"room_x_karak_limit", "curse_room_triggers",
                                       "game_mode", "game_mode_details"}
    assert set(offered["SKILL_RULES"]) == {"skill_bea_01", "skill_bea_02",
                                           "skill_bar_02", "skill_alc_01"}


@pytest.mark.parametrize("change", [
    {"PLAYER_FEATURES": {"max_hp": 50}},
    {"TURN_RULES": {"total_of_actions": 9}},
    {"GENERAL": {"max_of_players": 9}},
    {"SKILL_RULES": {"skill_acr_02": {"total_of_actions_override": 20}}},
    {"SKILL_RULES": {"skill_alc_01": {"ignore_loss_up_to": "three"}}},
    {"SKILL_RULES": {"skill_bar_02": {"dmg_groups": {"7": [1]}}}},
    {"GENERAL": {"room_x_karak_limit": 9, "typo_limit": 1}},
])
def test_anything_else_is_refused_and_nothing_is_kept(change):
    service = lobby()
    before = rules(service)

    with pytest.raises(ValueError):
        service.set_runtime_config(change)

    assert rules(service) == before


def test_a_game_starts_with_the_file_fundamentals_and_the_lobby_rules():
    service = lobby()
    service.set_runtime_config({"GENERAL": {"room_x_karak_limit": 9},
                                "SKILL_RULES": {"skill_alc_01": {"ignore_loss_up_to": 4}}})
    service.add_player("Aderyn")
    service.assign_profession("p1", "alchemist")

    config = service.export_game_setup()["runtime_config"]

    assert config["GENERAL"]["room_x_karak_limit"] == 9
    assert config["GENERAL"]["max_of_players"] == GENERAL["max_of_players"]
    assert config["PLAYER_FEATURES"] == PLAYER_FEATURES
    assert config["TURN_RULES"] == TURN_RULES
    assert config["SKILL_RULES"]["skill_alc_01"] == {"ignore_loss_up_to": 4}
    assert config["SKILL_RULES"]["skill_acr_02"] == SKILL_RULES["skill_acr_02"]


def test_no_more_players_than_the_game_is_for():
    service = lobby()
    for number in range(GENERAL["max_of_players"]):
        service.add_player(f"player {number}")

    with pytest.raises(ValueError, match="at most"):
        service.add_player("one too many")


def test_the_barbarian_table_comes_back_from_the_browser_with_text_keys():
    service = lobby()

    service.set_runtime_config({"SKILL_RULES": {"skill_bar_02": {
        "dmg_groups": {"0": [5, 4], "1": [3], "2": [2, 1]}}}})

    assert rules(service)["SKILL_RULES"]["skill_bar_02"]["dmg_groups"] == {0: [5, 4], 1: [3], 2: [2, 1]}


def game_with_lobby_rules(change, profession, skill, hp):
    """A started game whose skill rules were changed the way the lobby changes them."""
    service = lobby()
    service.set_runtime_config({"SKILL_RULES": change})
    service.add_player("Aderyn")
    service.assign_profession("p1", profession)
    graph, me, tile = make_game(profession, [skill], hp=hp)
    graph.apply_runtime_config(service.export_game_setup()["runtime_config"])
    return graph, me, tile


@pytest.mark.parametrize("hp_values_for_plus_two, expected", [([2, 1], 4), ([4], 6)])
def test_the_barbarian_bonus_follows_the_lobby_table(monkeypatch, hp_values_for_plus_two, expected):
    # At 4 HP the file's table gives +1; these lobby tables give nothing, or +2.
    table = {"0": [5], "1": [3], "2": hp_values_for_plus_two}
    graph, me, tile = game_with_lobby_rules({"skill_bar_02": {"dmg_groups": table}},
                                            "barbarian", "skill_bar_01", hp=4)
    dice = iter((2, 2))
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.start_entity_fight_on_current_tile()

    graph.toss_current_fight()                                       # rebuilt after the toss

    assert graph.current_fight_state.challenged_side.total == expected      # the dice give 4


@pytest.mark.parametrize("allowed, expected", [(False, 4), (True, 5)])
def test_ambush_in_the_arena_follows_the_lobby_rule(monkeypatch, allowed, expected):
    graph, me, tile = game_with_lobby_rules({"skill_bea_01": {"allow_in_arena_pvp": allowed}},
                                            "beasthunter", "skill_bea_01", hp=5)
    tile.entity_id = tile.entity_hp = None
    tile.feature = "arena"
    graph.turn_state.mode = "awaiting_arena_target_choice"
    graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1, "tile_x": 1, "tile_y": 0}
    dice = iter((2, 2))
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.choose_arena_opponent(2)

    graph.toss_current_fight(role="initiator")
    graph.execute_runtime_action(CommitFightRoleFreeAction(role="initiator"))

    assert graph.current_fight_state.initiator_side.total == expected
