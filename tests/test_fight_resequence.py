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


# ------------------------------- a Warrior is revived only after all of the damage

def arena_lost_with_own_bomb(monkeypatch, *, challenged_hp):
    """Player 2 (Warrior) throws a Poison Bomb and still loses the Arena to player 1."""
    graph, me, tile = make_game("barbarian", [], hp=5)
    tile.entity_id = tile.entity_hp = None
    tile.feature = "arena"
    warrior = graph._find_player_by_player_id(2)
    warrior.skills = set(WARRIOR)
    warrior.set_hp(challenged_hp)
    warrior.inventory.scroll_slots[0] = "p_bomb"
    graph.turn_state.mode = "awaiting_arena_target_choice"
    graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1, "tile_x": 1, "tile_y": 0}

    dice = iter((6, 6, 1, 1))                                      # 12 against 4
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.choose_arena_opponent(2)
    graph.toss_current_fight(role="initiator")
    graph.execute_runtime_action(CommitFightRoleFreeAction(role="initiator"))
    graph.toss_current_fight(role="challenged")
    graph.toggle_current_fight_scroll("scroll_0", role="challenged")
    graph.execute_runtime_action(CommitFightRoleFreeAction(role="challenged"))
    return warrior, graph.resolve_current_fight()


@pytest.mark.parametrize("hp", [1, 2, 3])
def test_a_warrior_knocked_out_by_a_loss_and_his_own_bomb_ends_on_full_hp(monkeypatch, hp):
    # -1 for the loss, -2 for the bomb: whichever of the two takes the last HP, the
    # skill comes after both.
    warrior, result = arena_lost_with_own_bomb(monkeypatch, challenged_hp=hp)

    assert result["outcome"] == "initiator_win"
    assert warrior.hp == warrior.max_hp
    assert (warrior.x, warrior.y) == (0, 0)


# ---------------- Backstab: a tie is the Thief's win, decided after every number is in

def assert_thief_wins_a_level_fight(prediction_or_fight, role):
    prediction = prediction_or_fight["prediction"]
    assert prediction["initiator_total"] == prediction["challenged_total"]      # no point added
    assert prediction["raw_outcome"] == "draw"
    assert prediction["predicted_outcome"] == f"{role}_win"


def thief_against_a_rat(monkeypatch, dice, *, skills=("skill_thi_01",), scroll=None):
    graph, me, tile = make_game("thief", list(skills), hp=5)                    # Rat: 5
    me.inventory.scroll_slots[0] = scroll
    values = iter(dice)
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(values))
    graph.start_entity_fight_on_current_tile()
    graph.toss_current_fight()
    return graph, tile


def current(graph):
    return graph.current_fight_state.to_dict()


def test_a_tie_is_won_by_the_thief_without_any_extra_point(monkeypatch):
    graph, tile = thief_against_a_rat(monkeypatch, (2, 3))

    assert_thief_wins_a_level_fight(current(graph), "challenged")
    result = graph.resolve_current_fight()

    assert result["outcome"] == "challenged_win" and tile.entity_id is None


def test_the_winner_follows_every_scroll_switched_on_or_off(monkeypatch):
    graph, tile = thief_against_a_rat(monkeypatch, (2, 2), scroll="fireball")    # 4, then 5

    assert current(graph)["prediction"]["predicted_outcome"] == "initiator_win"
    graph.toggle_current_fight_scroll("scroll_0")
    assert_thief_wins_a_level_fight(current(graph), "challenged")
    graph.toggle_current_fight_scroll("scroll_0")
    assert current(graph)["prediction"]["predicted_outcome"] == "initiator_win"


def test_the_winner_follows_a_reroll(monkeypatch):
    graph, tile = thief_against_a_rat(monkeypatch, (1, 1, 2, 3),
                                      skills=("skill_thi_01", "skill_wrr_01"))

    graph.reroll_current_fight_both_dice("skill_wrr_01")

    assert_thief_wins_a_level_fight(current(graph), "challenged")


@pytest.mark.parametrize("thief_role", ["initiator", "challenged"])
def test_the_arena_names_the_thief_as_winner_as_soon_as_both_sides_are_final(monkeypatch, thief_role):
    graph, me, tile = make_game("barbarian", [], hp=5)
    tile.entity_id = tile.entity_hp = None
    tile.feature = "arena"
    other = graph._find_player_by_player_id(2)
    me.skills, other.skills = set(), set()
    (me if thief_role == "initiator" else other).skills = {"skill_thi_01"}
    other.set_hp(5)
    graph.turn_state.mode = "awaiting_arena_target_choice"
    graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1, "tile_x": 1, "tile_y": 0}
    dice = iter((3, 4, 3, 4))
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.choose_arena_opponent(2)

    for role in ("initiator", "challenged"):
        graph.toss_current_fight(role=role)
        graph.execute_runtime_action(CommitFightRoleFreeAction(role=role))

    assert_thief_wins_a_level_fight(current(graph), thief_role)
    result = graph.resolve_current_fight()
    assert result["outcome"] == f"{thief_role}_win"


# ---------------- Skin of Steel: the limit comes from SKILL_RULES

def alchemist_against_a_rat(monkeypatch, dice, *, limit=None):
    graph, me, tile = make_game("alchemist", ["skill_alc_01"], hp=5)            # Rat: 5
    if limit is not None:
        graph.rules_skill["skill_alc_01"]["ignore_loss_up_to"] = limit
    result = fight(graph, monkeypatch, dice)
    assert result["outcome"] == "initiator_win"
    # Read straight after the damage: the loser retreats onto the fountain, which heals.
    return result["hp_consequence"]["hp_after"]


@pytest.mark.parametrize("dice, lost_by, hp_left", [((2, 2), 1, 5), ((1, 2), 2, 5), ((1, 1), 3, 4)])
def test_skin_of_steel_ignores_a_loss_up_to_the_limit(monkeypatch, dice, lost_by, hp_left):
    assert alchemist_against_a_rat(monkeypatch, dice) == hp_left


@pytest.mark.parametrize("limit, hp_left", [(0, 4), (2, 4), (3, 5)])
def test_the_limit_can_be_changed_for_a_game(monkeypatch, limit, hp_left):
    assert alchemist_against_a_rat(monkeypatch, (1, 1), limit=limit) == hp_left          # lost by 3


@pytest.mark.parametrize("thief_role", ["initiator", "challenged"])
def test_a_tie_lost_to_backstab_costs_the_alchemist_nothing(monkeypatch, thief_role):
    graph, me, tile = make_game("barbarian", [], hp=5)
    tile.entity_id = tile.entity_hp = None
    tile.feature = "arena"
    other = graph._find_player_by_player_id(2)
    thief, alchemist = (me, other) if thief_role == "initiator" else (other, me)
    thief.skills, alchemist.skills = {"skill_thi_01"}, {"skill_alc_01"}
    thief.set_hp(5)
    alchemist.set_hp(5)
    graph.turn_state.mode = "awaiting_arena_target_choice"
    graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1, "tile_x": 1, "tile_y": 0}
    dice = iter((3, 4, 3, 4))
    monkeypatch.setattr(fsb.random, "randint", lambda a, b: next(dice))
    graph.choose_arena_opponent(2)
    for role in ("initiator", "challenged"):
        graph.toss_current_fight(role=role)
        graph.execute_runtime_action(CommitFightRoleFreeAction(role=role))

    result = graph.resolve_current_fight()

    assert result["outcome"] == f"{thief_role}_win"
    assert alchemist.hp == 5


# ---------------- curse and poison come from fights only, never from the blast

@pytest.mark.parametrize("monster", ["Mummy", "GiantSnake"])
def test_a_monster_killed_by_the_blast_just_dies(monkeypatch, monster):
    graph, me, tile = make_game("thief", [], hp=5, bomb=True)
    beside = graph.get_tile(2, 0)
    beside.entity_id, beside.entity_hp = monster, 1

    fight(graph, monkeypatch, (6, 6), toggles=[("scroll", "scroll_0")])

    assert beside.entity_id is None and beside.object_id is not None      # dead, loot dropped
    assert graph.turn_state.pending_curse_choice is None
    assert graph.turn_state.pending_poison_choice is None



# ------------------------------------- the blast harms the living and the undead only

@pytest.mark.parametrize("entity_id, hp, harmed", [
    ("GiantRat", 3, True),            # living
    ("SkeletonKing", 3, True),        # undead
    ("ExitHatch", 3, False),          # an item, although a fight can damage it
    ("Chest", 1, False),              # an item
])
def test_the_blast_harms_the_living_and_the_undead_only(entity_id, hp, harmed):
    graph, me, tile = make_game("barbarian", [], hp=5)
    nearby = graph.get_tile(2, 0)
    nearby.entity_id, nearby.entity_hp = entity_id, hp
    graph._fight_used_p_bomb_for_role = lambda **kw: True
    fight_state = SimpleNamespace(context=SimpleNamespace(tile_x=1, tile_y=0))

    blast = graph._apply_p_bomb_blast_consequences_for_role(
        player=me, fight_state=fight_state, role="challenged")

    assert nearby.entity_hp == (hp - 1 if harmed else hp)
    assert len(blast["affected_entities"]) == (1 if harmed else 0)
