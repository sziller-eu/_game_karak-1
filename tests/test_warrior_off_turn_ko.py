"""A Warrior knocked out while it is not their turn: skill_wrr_02 runs by itself.

No one is asked anything. The entrance (0,0) is the automatic fountain; once it has
collapsed the Warrior stays where they are. Whose turn it is decides everything:
the turn owner keeps the normal, interactive reaction.
"""
from __future__ import annotations

from types import SimpleNamespace

from app.engine.game_engine import DungeonGraph
from app.engine.runtime import TileNode

WARRIOR_SKILLS = ["skill_wrr_01", "skill_wrr_02"]


def make_game(*, warrior_is_active: bool = False) -> DungeonGraph:
    graph = DungeonGraph()
    heroes = [
        {"player_id": 1, "profession": "barbarian", "skills": []},
        {"player_id": 2, "profession": "warrior", "skills": WARRIOR_SKILLS},
        {"player_id": 3, "profession": "scout", "skills": []},
    ]
    if warrior_is_active:
        heroes[0], heroes[1] = heroes[1], heroes[0]
    graph.setup_players_from_lobby(heroes)
    for x, y in [(1, 0), (2, 0), (0, -1), (1, -1)]:
        graph.add_tile(x, y, TileNode(x=x, y=y, archetype_id="corridor", img_base="x", tile_type="corridor",
                                      doors_base={"N": True, "E": True, "S": True, "W": True}))
    return graph


def player(graph, player_id):
    return graph._find_player_by_player_id(player_id)


def place(who, x, y):
    who.x, who.y = x, y


def knock_out(graph, who, source="test"):
    who.set_hp(1)
    return graph.apply_hp_delta_to_player(player=who, delta=-1, source=source)


def test_off_turn_warrior_is_sent_to_the_entrance_with_the_skill_effect():
    graph = make_game()
    warrior = player(graph, 2)
    place(warrior, 2, 0)
    warrior.poisoned_skill_ids = {"skill_wrr_01"}

    result = knock_out(graph, warrior)

    assert (warrior.x, warrior.y) == (0, 0)
    assert warrior.hp == warrior.max_hp
    assert warrior.poisoned_skill_ids == set()
    assert result["hp_after"] == 0                       # the hit itself is still reported
    assert result["ko_auto_reaction"]["placement"] == "teleported_to_entrance"


def test_off_turn_warrior_leaves_nothing_pending_and_the_turn_untouched():
    graph = make_game()
    warrior = player(graph, 2)
    place(warrior, 2, 0)
    mode_before = graph.turn_state.mode

    result = knock_out(graph, warrior)

    assert result["ko_reaction"] is None
    assert graph.turn_state.pending_ko_reaction is None
    assert graph.turn_state.mode == mode_before
    assert graph.turn_state.owner_player_id == 1


def test_collapsed_entrance_means_the_warrior_stays_but_the_skill_still_runs():
    graph = make_game()
    warrior = player(graph, 2)
    for who in graph.players:
        place(who, 2, 0)
    graph.collapse_tile((0, 0), dungeon_round=1)
    assert graph.get_tile(0, 0).feature is None

    result = knock_out(graph, warrior)

    assert (warrior.x, warrior.y) == (2, 0)
    assert warrior.hp == warrior.max_hp
    assert result["ko_auto_reaction"]["placement"] == "stayed_in_place"
    assert graph.turn_state.pending_ko_reaction is None


def test_warrior_already_on_the_entrance_stays_and_is_healed():
    graph = make_game()
    warrior = player(graph, 2)
    place(warrior, 0, 0)

    result = knock_out(graph, warrior)

    assert (warrior.x, warrior.y) == (0, 0)
    assert warrior.hp == warrior.max_hp
    assert result["ko_auto_reaction"]["placement"] == "stayed_in_place"


def test_the_turn_owner_keeps_the_interactive_reaction():
    graph = make_game(warrior_is_active=True)
    warrior = player(graph, 2)
    assert graph.turn_state.owner_player_id == warrior.player_id
    place(warrior, 2, 0)

    result = knock_out(graph, warrior)

    assert result["ko_auto_reaction"] is None
    assert result["ko_reaction"]["reaction_id"] == "skill_wrr_02"
    assert graph.turn_state.mode == "awaiting_ko_reaction_choice"
    assert graph.turn_state.pending_ko_reaction["affected_player_id"] == warrior.player_id
    assert (warrior.x, warrior.y) == (2, 0)              # nothing moved until they choose
    assert warrior.hp == 0


def test_other_heroes_knocked_out_off_turn_are_left_alone():
    graph = make_game()
    scout = player(graph, 3)
    place(scout, 2, 0)

    result = knock_out(graph, scout)

    assert (scout.x, scout.y) == (2, 0)
    assert scout.hp == 0
    assert result["ko_reaction"] is None and result["ko_auto_reaction"] is None


def test_a_warrior_without_the_skill_active_is_not_rescued():
    graph = make_game()
    warrior = player(graph, 2)
    place(warrior, 2, 0)
    warrior.poisoned_skill_ids = {"skill_wrr_02"}        # poison switches that very skill off

    result = knock_out(graph, warrior)

    assert (warrior.x, warrior.y) == (2, 0)
    assert warrior.hp == 0
    assert result["ko_auto_reaction"] is None


def test_a_warrior_already_knocked_out_is_not_rescued_by_a_further_hit():
    graph = make_game()
    warrior = player(graph, 2)
    place(warrior, 2, 0)
    warrior.set_hp(0)

    result = graph.apply_hp_delta_to_player(player=warrior, delta=-1, source="test")

    assert (warrior.x, warrior.y) == (2, 0)
    assert warrior.hp == 0
    assert result["ko_auto_reaction"] is None


def test_bomb_blast_does_not_hit_a_warrior_again_where_the_skill_sent_him():
    # The blast is centred on (1,-1); (0,-1) comes before (0,0) in the sweep, so the
    # Warrior is sent to (0,0) before that tile is reached.
    graph = make_game()
    bomber, warrior, scout = player(graph, 1), player(graph, 2), player(graph, 3)
    place(bomber, 1, -1)
    place(warrior, 0, -1)
    place(scout, 0, 0)
    warrior.set_hp(1)
    scout_hp = scout.hp
    graph._fight_used_p_bomb_for_role = lambda **kw: True
    fight = SimpleNamespace(context=SimpleNamespace(tile_x=1, tile_y=-1))

    result = graph._apply_p_bomb_blast_consequences(player=bomber, fight_state=fight)

    assert (warrior.x, warrior.y) == (0, 0)
    assert warrior.hp == warrior.max_hp                  # healed by the skill, not hit again
    assert scout.hp == scout_hp - 1                      # the one already there is hit once
    assert result.get("ko_reaction") is None
    assert graph.turn_state.pending_ko_reaction is None
    assert graph.turn_state.mode != "awaiting_ko_reaction_choice"


def test_arena_loser_who_is_a_warrior_is_sent_off_without_a_question():
    graph = make_game()
    initiator, warrior = player(graph, 1), player(graph, 2)
    place(warrior, 2, 0)
    warrior.set_hp(1)
    side = lambda: SimpleNamespace(choices=SimpleNamespace(selected_skill_ids=set()))
    fight = SimpleNamespace(
        initiator_side=side(), challenged_side=side(),
        prediction=SimpleNamespace(initiator_total=9, challenged_total=8),
    )

    result = graph._apply_arena_pvp_hp_consequences(
        fight_state=fight, outcome="initiator_win", initiator=initiator, challenged=warrior)

    assert result["ko_reaction"] is None
    assert (warrior.x, warrior.y) == (0, 0)
    assert warrior.hp == warrior.max_hp
    assert graph.turn_state.pending_ko_reaction is None
