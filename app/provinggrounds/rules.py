"""The fight rules, written down a second time and compared with what the engine did.

These are deliberately NOT derived from engine code: they state what the owner agreed
and what the skill texts promise, so that a fight where the engine disagrees shows up.
A failed check is a finding to look at: either the engine or this file is wrong.
"""
from __future__ import annotations

from typing import Any, Optional

from app.core.config import SKILL_RULES
from app.domain.game_entities import get_entity_by_id
from app.provinggrounds.arena import FIGHT_TILE, CAME_FROM, HERO_ID, OPPONENT_ID

ADJACENT = {(FIGHT_TILE[0] + dx, FIGHT_TILE[1] + dy)
            for dx in (-1, 0, 1) for dy in (-1, 0, 1) if (dx, dy) != (0, 0)}


def _by_id(state: dict[str, Any]) -> dict[int, dict[str, Any]]:
    return {p["id"]: p for p in state["players"]}


def _active(player: dict[str, Any], skill: str, professions_skill: str) -> bool:
    """Does this player's profession give the skill, and is it neither cursed nor poisoned away?"""
    return (player["profession"] == professions_skill and skill not in player["poisoned"]
            and not (player["cursed"] and "amulet_o" not in player["scrolls"]))


def check(session) -> list[dict[str, str]]:
    results: list[dict[str, str]] = []

    def rule(name: str, ok: Optional[bool], detail: str = "") -> None:
        if ok is None:
            return
        results.append({"rule": name, "status": "pass" if ok else "fail",
                        "detail": "" if ok else detail})

    if session.error:
        rule("The engine accepts every step it offered", False,
             f"{session.error['type']}: {session.error['message']}")

    final = session.frames[-1]["state"]
    waiting = str(final["turn"]["mode"]).startswith("awaiting_")
    rule("Nothing is left waiting with no way to answer it",
         not (waiting and session.options() is None and not session.error),
         f"turn mode is {final['turn']['mode']}")
    rule("Every HP stays between 0 and the maximum",
         all(0 <= p["hp"] <= p["max_hp"] for f in session.frames for p in f["state"]["players"]))

    if session.before_resolve is None or session.outcome is None:
        return results

    before, after = _by_id(session.before_resolve), _by_id(final)
    fight = session.last_fight
    outcome = session.outcome
    finished = session.options() is None and not session.error
    modes = [f["state"]["turn"]["mode"] for f in session.frames]

    def choices(role: str) -> dict[str, Any]:
        return fight[f"{role}_side"].get("choices") or {}

    def selected_scrolls(pid: int, role: str) -> list[tuple[int, str]]:
        found = []
        for slot in choices(role).get("selected_scroll_slot_ids", []):
            index = int(slot.rsplit("_", 1)[-1])
            found.append((index, before[pid]["scrolls"][index]))
        return found

    fighters = {HERO_ID: "initiator" if session.kind == "arena" else "challenged"}
    if session.kind == "arena":
        fighters[OPPONENT_ID] = "challenged"

    bombs = sum(1 for pid, role in fighters.items()
                if any(item == "p_bomb" for _, item in selected_scrolls(pid, role)))

    # ---- what the fight costs each fighter
    lost = {HERO_ID: outcome == "initiator_win"}
    if session.kind == "arena":
        lost = {HERO_ID: outcome == "challenged_win", OPPONENT_ID: outcome == "initiator_win"}

    knocked: dict[int, bool] = {}
    revived: dict[int, bool] = {}
    for pid, role in fighters.items():
        me = before[pid]
        cost = 0
        if "skill_wlk_01" in choices(role).get("selected_skill_ids", []):
            cost += 1
        if any(item == "p_bomb" for _, item in selected_scrolls(pid, role)):
            cost += 2
        if lost[pid]:
            margin = abs(fight["prediction"]["initiator_total"] - fight["prediction"]["challenged_total"])
            harmless = (session.kind == "monster"
                        and get_entity_by_id(session.scenario["monster"]["id"])["sort"] == "ITM")
            # A narrow loss costs the Alchemist nothing; a Backstab tie is a loss by 0.
            armoured = (_active(me, "skill_alc_01", "alchemist")
                        and margin <= SKILL_RULES["skill_alc_01"]["ignore_loss_up_to"])
            if not harmless and not armoured:
                cost += 1
        knocked[pid] = me["hp"] > 0 and me["hp"] - cost <= 0
        revived[pid] = knocked[pid] and _active(me, "skill_wrr_02", "warrior")
        expected = max(0, me["hp"] - cost)
        now = after[pid]
        on_fountain = any((t["x"], t["y"]) == (now["x"], now["y"]) and t["feature"] == "fountain"
                          for t in final["tiles"])
        name = me["name"]
        if revived[pid]:
            if finished:
                rule(f"{name}: a Warrior revived by the skill ends on full HP",
                     now["hp"] == now["max_hp"], f"HP {now['hp']}")
        elif not on_fountain:
            rule(f"{name}: HP after the fight is what the costs add up to",
                 now["hp"] == expected, f"expected {expected}, got {now['hp']}")

    # ---- the Poison Bomb and everyone else
    for pid, me in before.items():
        if pid in fighters:
            continue
        now = after[pid]
        # A bomb costs its thrower 2 HP and everyone next to the fight 1 HP.
        caught = bombs if (me["x"], me["y"]) in ADJACENT else 0
        left = me["hp"] - caught
        if caught and me["hp"] > 0 and left <= 0 and _active(me, "skill_wrr_02", "warrior"):
            rule(f"{me['name']}: a Warrior knocked out off turn comes back on full HP",
                 now["hp"] == now["max_hp"], f"HP {now['hp']}")
        else:
            rule(f"{me['name']}: hit only by a Poison Bomb, and only when next to the fight",
                 now["hp"] == max(0, left), f"expected {max(0, left)}, got {now['hp']}")

    # ---- monsters next to the fight
    for old, new in zip(session.before_resolve["nearby"], final["nearby"]):
        # Poison harms the living and the undead; an item next to the fight is unharmed.
        animated = bool(old["id"]) and get_entity_by_id(old["id"])["sort"] in ("LIV", "UND")
        left = old["hp"] - (bombs if animated else 0)
        rule(f"{old['id']} nearby: loses 1 HP to a Poison Bomb if living or undead, nothing otherwise",
             (new["id"] is None) if left <= 0 else (new["id"] == old["id"] and new["hp"] == left),
             f"expected {max(0, left)} HP, got {new['hp'] if new['id'] else 0}")

    # ---- scrolls are used up
    for pid, role in fighters.items():
        for index, item in selected_scrolls(pid, role):
            kept = _active(before[pid], "skill_wiz_01", "wizard") and item in ("fist", "fireball")
            if item == "dagger":
                continue
            stolen_back = any(s.get("op") == "loot" for s in session.steps)
            if stolen_back:
                continue
            now = after[pid]["scrolls"][index]
            rule(f"{before[pid]['name']}: {item} is " + ("kept (Magical Affinity)" if kept else "used up"),
                 (now == item) if kept else (now is None), f"slot now holds {now}")

    hero_before, hero_after = before[HERO_ID], after[HERO_ID]
    turn_passed = (final["turn"]["owner"] != HERO_ID
                   or final["turn"]["nr"] != session.before_resolve["turn"]["nr"])

    if session.kind == "monster":
        monster_before, monster_after = session.before_resolve["monster"], final["monster"]
        monster_id = monster_before["id"]
        won = outcome == "challenged_win"
        should_hp = monster_before["hp"] - (1 if won else 0)
        dead = won and should_hp <= 0
        if dead:
            rule("A won fight takes 1 HP: the monster dies", monster_after["id"] is None,
                 f"still there with {monster_after['hp']} HP")
            rule("A dead monster leaves its loot",
                 final["ground"] == get_entity_by_id(monster_id)["loot_id"], f"ground: {final['ground']}")
        else:
            rule("The monster loses HP only when the fight is won",
                 monster_after["id"] == monster_id and monster_after["hp"] == should_hp,
                 f"expected {should_hp} HP, got {monster_after['hp']}")

        where = (hero_after["x"], hero_after["y"])
        if not revived[HERO_ID]:
            expected_tile = FIGHT_TILE if dead else CAME_FROM
            rule("The monster died: the hero stays" if dead else "The monster lives: the hero retreats",
                 where == expected_tile, f"hero is at {where}")

        if dead and monster_id in ("Mummy", "GiantSnake"):
            asked = "awaiting_curse_choice" if monster_id == "Mummy" else "awaiting_poison_choice"
            if finished:
                rule(f"Killing the {monster_id} always hands out its "
                     + ("curse" if monster_id == "Mummy" else "poison"), asked in modes,
                     "the choice was never offered")

        if finished and knocked[HERO_ID]:
            rule("A knocked-out hero picks up no loot and the turn ends",
                 final["turn"]["mode"] != "item_pickup" and turn_passed,
                 f"mode {final['turn']['mode']}, owner {final['turn']['owner']}")
        elif finished and dead:
            rule("A conscious winner stays in turn (loot, or carries on)",
                 not turn_passed and final["turn"]["mode"] in ("item_pickup", "idle"),
                 f"mode {final['turn']['mode']}, owner {final['turn']['owner']}")
    else:
        for pid in fighters:
            if revived[pid]:
                continue
            rule(f"{before[pid]['name']}: stays on the Arena tile",
                 (after[pid]["x"], after[pid]["y"]) == FIGHT_TILE
                 or (after[pid]["x"], after[pid]["y"]) == (before[pid]["x"], before[pid]["y"]),
                 f"is at {(after[pid]['x'], after[pid]['y'])}")
        winner = {"initiator_win": HERO_ID, "challenged_win": OPPONENT_ID}.get(outcome)
        if winner and knocked[winner]:
            rule("A knocked-out winner cannot steal", "awaiting_arena_loot_choice" not in modes,
                 "the loot choice was offered")
        if finished and knocked[HERO_ID]:
            rule("A knocked-out challenger's turn ends", turn_passed,
                 f"mode {final['turn']['mode']}, owner {final['turn']['owner']}")

    return results
