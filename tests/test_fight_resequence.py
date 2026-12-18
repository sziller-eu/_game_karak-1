"""Entity fights: damage first, position by the monster, aftermath only for the conscious.

Every test plays a real fight (real dice, real skill and scroll toggles) on a real
DungeonGraph; only the dice are fixed. Player 1 is the active hero and stands on (1,0)
with the monster, player 2 (a Scout) waits on the entrance (0,0).

Rules under test:
- a won fight always damages the monster, whatever it cost the player
  (own sacrifice, own Poison Bomb);
- the monster dies at 0 HP and only then: the player stays if it died, retreats if not;
- a player knocked out in the fight (even if a skill revives them) does not pick up
  loot, but a killed Mummy / Giant Snake still gets its curse / poison handed out;
- the turn then ends.
"""
from __future__ import annotations

from types import SimpleNamespace

import pytest

import app.engine.fight_sheet_builder as fsb
from app.domain.character_catalog import get_character_class_resolved_by_profession
from app.engine.actions.runtime_actions import CommitFightRoleFreeAction
from app.engine.game_engine import DungeonGraph
from app.engine.runtime import TileNode

WARLOCK = ["skill_wlk_01", "skill_wlk_02"]
WARRIOR = ["skill_wrr_01", "skill_wrr_02"]
SACRIFICE = ("skill", "skill_wlk_01")
BOMB = ("scroll", "scroll_0")


def tile_at(graph, x, y):
    graph.add_tile(x, y, TileNode(x=x, y=y, archetype_id="corridor", img_base="x", tile_type="corridor",
                                  doors_base={"N": True, "E": True, "S": True, "W": True}))


def make_game(profession, skills, *, monster="GiantRat", monster_hp=None, hp=1, bomb=False,
              bystander_warrior=False):
    graph = DungeonGraph()
    scout_skills = get_character_class_resolved_by_profession("scout")["skills"]
    heroes = [
        {"player_id": 1, "profession": profession, "skills": skills},
        {"player_id": 2, "profession": "scout", "skills": scout_skills},
    ]
    if bystander_warrior:
        heroes.append({"player_id": 3, "profession": "warrior", "skills": WARRIOR})
    graph.setup_players_from_lobby(heroes)
    tile_at(graph, 1, 0)
    tile_at(graph, 2, 0)

    me = graph._find_player_by_player_id(1)
    me.x, me.y = 1, 0
    graph._sync_compat_player_position()
    me.set_hp(hp)
    if bomb:
        me.inventory.scroll_slots[0] = "p_bomb"

    tile = graph.get_tile(1, 0)
    tile.entity_id = monster
    tile.entity_hp = monster_hp if monster_hp is not None else 1

    if bystander_warrior:
        other = graph._find_player_by_player_id(3)
        other.x, other.y = 2, 0
        other.set_hp(1)
    return graph, me, tile


def fight(graph, monkeypatch, dice, toggles=()):
    values = iter(dice)
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(values))
    graph.start_entity_fight_on_current_tile()
    graph.toss_current_fight()
    for kind, ident in toggles:
        if kind == "skill":
            graph.toggle_current_fight_skill(ident)
        else:
            graph.toggle_current_fight_scroll(ident)
    return graph.resolve_current_fight()


def turn_owner(graph):
    return graph.turn_state.owner_player_id


# ---------------------------------------------------------------- the Warlock

def test_warlock_wins_by_sacrificing_his_last_hp_and_the_monster_dies_anyway(monkeypatch):
    graph, me, tile = make_game("warlock", WARLOCK, hp=1)

    result = fight(graph, monkeypatch, (2, 3), [SACRIFICE])      # 5 + 1 against 5

    assert result["outcome"] == "challenged_win"
    assert me.hp == 0
    assert tile.entity_id is None                                  # the monster took its hit
    assert tile.object_id == "dagger"                              # and dropped its loot
    assert len(graph.kill_log) == 1
    assert (me.x, me.y) == (1, 0)                                  # the monster died: he stays
    assert turn_owner(graph) == 2                                  # his turn is over
    assert not graph.turn_state.pending_item_pickup                # no pickup for the knocked-out


def test_the_same_fight_without_the_sacrifice_is_only_a_draw_and_he_retreats(monkeypatch):
    graph, me, tile = make_game("warlock", WARLOCK, hp=1)

    result = fight(graph, monkeypatch, (2, 3))                     # 5 against 5

    assert result["outcome"] == "draw"
    assert tile.entity_id == "GiantRat" and tile.entity_hp == 1
    assert (me.x, me.y) == (0, 0)


def test_knocked_out_by_a_loss_the_player_still_retreats_and_the_monster_stays(monkeypatch):
    graph, me, tile = make_game("barbarian", [], hp=1)

    result = fight(graph, monkeypatch, (1, 1))                     # 2 against 5

    assert result["outcome"] == "initiator_win"
    assert tile.entity_id == "GiantRat"
    assert (me.x, me.y) == (0, 0)
    assert turn_owner(graph) == 2


def test_a_win_that_only_wounds_a_tougher_monster_still_sends_the_knocked_out_player_back(monkeypatch):
    graph, me, tile = make_game("warlock", WARLOCK, hp=1, monster_hp=2)

    fight(graph, monkeypatch, (2, 3), [SACRIFICE])

    assert tile.entity_id == "GiantRat" and tile.entity_hp == 1    # hurt, not dead
    assert (me.x, me.y) == (0, 0)                                  # so he retreats
    assert not graph.kill_log


# ---------------------------------------------------------------- the Poison Bomb

def test_a_win_with_the_bomb_at_two_hp_kills_the_monster_and_knocks_the_player_out(monkeypatch):
    graph, me, tile = make_game("barbarian", [], hp=2, bomb=True)

    result = fight(graph, monkeypatch, (6, 6), [BOMB])

    assert result["outcome"] == "challenged_win"
    assert me.hp == 0
    assert tile.entity_id is None
    assert (me.x, me.y) == (1, 0)
    assert turn_owner(graph) == 2


def test_the_bomb_that_turns_a_loss_into_a_win_while_knocking_the_player_out(monkeypatch):
    graph, me, tile = make_game("barbarian", [], hp=2, bomb=True)

    result = fight(graph, monkeypatch, (2, 2), [BOMB])             # 4 + 2 against 5

    assert result["outcome"] == "challenged_win"
    assert me.hp == 0
    assert tile.entity_id is None
    assert (me.x, me.y) == (1, 0)


def test_a_conscious_winner_with_the_bomb_is_unchanged(monkeypatch):
    graph, me, tile = make_game("barbarian", [], hp=5, bomb=True)

    fight(graph, monkeypatch, (6, 6), [BOMB])

    assert me.hp == 3
    assert tile.entity_id is None
    assert turn_owner(graph) == 1
    assert graph.turn_state.mode == "item_pickup"                  # still picks up the loot


# ---------------------------------------------- curse and poison are owed regardless

def test_a_knocked_out_mummy_killer_still_hands_out_the_curse_and_then_the_turn_ends(monkeypatch):
    graph, me, tile = make_game("warlock", WARLOCK, monster="Mummy", hp=1)

    result = fight(graph, monkeypatch, (3, 4), [SACRIFICE])        # 7 + 1 against 7

    assert result["status"] == "fight_resolved_awaiting_curse"
    assert graph.turn_state.mode == "awaiting_curse_choice"
    assert me.hp == 0 and (me.x, me.y) == (1, 0)
    assert tile.entity_id is None

    graph.choose_curse_target(2)

    assert graph._find_player_by_player_id(2).is_cursed
    assert turn_owner(graph) == 2                                  # no pickup: the turn ended
    assert not graph.turn_state.pending_item_pickup
    assert not graph.turn_state.fight_knocked_out


def test_a_knocked_out_snake_killer_still_hands_out_the_poison_and_then_the_turn_ends(monkeypatch):
    graph, me, tile = make_game("warlock", WARLOCK, monster="GiantSnake", hp=1)
    victim = graph._find_player_by_player_id(2)
    skill = sorted(victim.skills)[0]

    result = fight(graph, monkeypatch, (3, 4), [SACRIFICE])

    assert result["status"] == "fight_resolved_awaiting_poison"
    assert graph.turn_state.mode == "awaiting_poison_choice"

    graph.choose_poison_target(2, skill)

    assert skill in victim.poisoned_skill_ids
    assert turn_owner(graph) == 2
    assert not graph.turn_state.pending_item_pickup


def test_a_conscious_mummy_killer_still_goes_on_to_pick_up_the_loot(monkeypatch):
    graph, me, tile = make_game("barbarian", [], monster="Mummy", hp=5)

    fight(graph, monkeypatch, (6, 6))
    graph.choose_curse_target(2)

    assert turn_owner(graph) == 1
    assert graph.turn_state.mode == "item_pickup"


# ---------------------------------------------------- the Warrior's own skill, in turn

def test_a_warrior_knocked_out_in_turn_kills_first_then_chooses_the_fountain(monkeypatch):
    graph, me, tile = make_game("warrior", WARRIOR, hp=2, bomb=True)

    result = fight(graph, monkeypatch, (6, 6), [BOMB])

    assert result["status"] == "fight_resolved_awaiting_ko_reaction"
    assert graph.turn_state.mode == "awaiting_ko_reaction_choice"
    assert tile.entity_id is None and tile.object_id == "dagger"   # killed before he was asked
    assert me.hp == 0

    graph.resolve_ko_reaction_fountain_choice(target_x=0, target_y=0)

    assert (me.x, me.y) == (0, 0) and me.hp == me.max_hp           # the skill did its work
    assert turn_owner(graph) == 2                                  # and the turn is over
    assert not graph.turn_state.pending_item_pickup                # revived, yet no pickup


def test_that_warrior_still_hands_out_the_curse_after_choosing_the_fountain(monkeypatch):
    graph, me, tile = make_game("warrior", WARRIOR, monster="Mummy", hp=2, bomb=True)

    fight(graph, monkeypatch, (6, 6), [BOMB])
    assert graph.turn_state.mode == "awaiting_ko_reaction_choice"

    graph.resolve_ko_reaction_fountain_choice(target_x=0, target_y=0)

    assert turn_owner(graph) == 1                                  # not over yet: a curse is owed
    assert graph.turn_state.mode == "awaiting_curse_choice"

    graph.choose_curse_target(2)

    assert graph._find_player_by_player_id(2).is_cursed
    assert turn_owner(graph) == 2
    assert not graph.turn_state.pending_item_pickup


def test_a_bystander_warrior_hit_by_the_blast_does_not_interrupt_the_winner(monkeypatch):
    graph, me, tile = make_game("barbarian", [], hp=5, bomb=True, bystander_warrior=True)
    warrior = graph._find_player_by_player_id(3)

    fight(graph, monkeypatch, (6, 6), [BOMB])

    assert (warrior.x, warrior.y) == (0, 0) and warrior.hp == warrior.max_hp   # sent off by his skill
    assert graph.turn_state.pending_ko_reaction is None
    assert tile.entity_id is None                                  # the winner's win counted
    assert turn_owner(graph) == 1
    assert graph.turn_state.mode == "item_pickup"                  # and carries on as usual


# --------------------------------------------- Arena: the knockout is remembered

def test_a_revived_warrior_is_still_remembered_as_knocked_out():
    graph, me, tile = make_game("barbarian", [])
    warrior = graph._find_player_by_player_id(2)
    warrior.skills = set(WARRIOR)                                  # off turn, standing on (1,0)
    warrior.x, warrior.y = 1, 0
    warrior.set_hp(2)
    graph._fight_used_p_bomb_for_role = lambda **kw: True
    fight_state = SimpleNamespace(context=SimpleNamespace(tile_x=1, tile_y=0))

    blast = graph._apply_p_bomb_blast_consequences_for_role(
        player=warrior, fight_state=fight_state, role="challenged")

    assert warrior.hp == warrior.max_hp                            # the skill revived him...
    assert graph._knocked_out_player_ids(blast) == {warrior.player_id}   # ...but he was knocked out


def test_nobody_is_remembered_as_knocked_out_when_nobody_dropped_to_zero():
    graph, me, tile = make_game("barbarian", [], hp=5)
    other = graph._find_player_by_player_id(2)
    other.x, other.y = 1, 0
    graph._fight_used_p_bomb_for_role = lambda **kw: True
    fight_state = SimpleNamespace(context=SimpleNamespace(tile_x=1, tile_y=0))

    blast = graph._apply_p_bomb_blast_consequences_for_role(
        player=me, fight_state=fight_state, role="challenged")

    assert graph._knocked_out_player_ids(blast) == set()


# ------------------------------------- Arena PvP, played through for real

def arena_fight(monkeypatch, *, challenged_hp, challenged_skills):
    """Player 1 (Barbarian) triggers the Arena and summons player 2, who throws a Poison
    Bomb and beats him 14 to 2. Returns the graph and the challenged player."""
    graph, me, tile = make_game("barbarian", [], hp=5)
    tile.entity_id = tile.entity_hp = None
    tile.feature = "arena"
    challenged = graph._find_player_by_player_id(2)
    challenged.skills = set(challenged_skills)
    challenged.set_hp(challenged_hp)
    challenged.inventory.scroll_slots[0] = "p_bomb"
    graph.turn_state.mode = "awaiting_arena_target_choice"
    graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1, "tile_x": 1, "tile_y": 0}

    dice = iter((1, 1, 6, 6))                                      # initiator 2, challenged 12
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.choose_arena_opponent(2)

    # The initiator acts and commits first, then the challenged side.
    graph.toss_current_fight(role="initiator")
    graph.execute_runtime_action(CommitFightRoleFreeAction(role="initiator"))
    graph.toss_current_fight(role="challenged")
    graph.toggle_current_fight_scroll("scroll_0", role="challenged")
    graph.execute_runtime_action(CommitFightRoleFreeAction(role="challenged"))

    result = graph.resolve_current_fight()
    return graph, challenged, result


def test_a_challenged_warrior_who_wins_but_is_knocked_out_by_his_bomb_cannot_steal(monkeypatch):
    graph, warrior, result = arena_fight(monkeypatch, challenged_hp=2, challenged_skills=WARRIOR)

    assert result["outcome"] == "challenged_win"
    assert warrior.hp == warrior.max_hp                            # his skill revived him...
    assert graph.turn_state.mode != "awaiting_arena_loot_choice"   # ...but the steal is never offered
    assert result["status"] == "arena_pvp_resolved_turn_ended"
    assert turn_owner(graph) == 2


def test_a_challenged_winner_who_stays_conscious_may_still_steal(monkeypatch):
    graph, winner, result = arena_fight(monkeypatch, challenged_hp=5, challenged_skills=[])

    assert result["outcome"] == "challenged_win"
    assert graph.turn_state.mode == "awaiting_arena_loot_choice"
