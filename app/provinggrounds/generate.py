"""Make fights up, play them to the end, and sum up what the rules said."""
from __future__ import annotations

import random
from typing import Any, Optional

from app.domain.character_catalog import get_character_class_resolved_by_profession
from app.domain.game_entities import get_entity_by_id
from app.provinggrounds.arena import (
    HERO_ID, OPPONENT_ID, SPOTS, Session, monster_ids, professions,
)

WEAPONS = ("dagger", "sword", "axe", "kris", "hammer")
MAX_REROLLS = 3


def roll(rng: random.Random) -> int:
    return rng.randint(1, 6)


def random_fighter(rng: random.Random, profession: Optional[str] = None) -> dict[str, Any]:
    profession = profession or rng.choice(professions())
    skills = get_character_class_resolved_by_profession(profession)["skills"]
    scroll_pool = ["p_bomb", "fist", "fireball"] + (["dagger"] if profession == "acrobat" else [])
    return {
        "profession": profession,
        # Low HP is where the interesting cases are.
        "hp": rng.choice([1, 1, 2, 2, 3, 4, 5]),
        "weapons": [rng.choice(WEAPONS) if rng.random() < 0.5 else None for _ in range(2)],
        "scrolls": [rng.choice(scroll_pool) if rng.random() < 0.35 else None for _ in range(3)],
        "treasure": rng.choice([0, 0, 10, 25]),
        "cursed": rng.random() < 0.08,
        "poisoned": [rng.choice(skills)] if rng.random() < 0.08 else [],
    }


def random_scenario(rng: random.Random, locks: dict[str, Any]) -> dict[str, Any]:
    """A random fight setup. ``locks`` pins what should not vary."""
    kind = locks.get("kind") or ("arena" if rng.random() < 0.2 else "monster")
    scenario: dict[str, Any] = {
        "kind": kind,
        "hero": random_fighter(rng, locks.get("profession")),
        "situation": {
            "actions_used": rng.randint(0, 3),
            "discovered_now": rng.random() < 0.4,
            "came_from_fountain": rng.random() < 0.08,
            "entrance_collapsed": rng.random() < 0.08,
        },
        "bystanders": [],
        "steps": [],
    }
    if kind == "arena":
        scenario["opponent"] = random_fighter(rng, locks.get("opponent"))
    else:
        monster = locks.get("monster") or rng.choice(monster_ids())
        max_hp = get_entity_by_id(monster)["hp"]
        scenario["monster"] = {"id": monster, "hp": rng.randint(1, max_hp)}
    spots = rng.sample(list(SPOTS), rng.choice([0, 0, 1, 2]))
    if rng.random() < 0.15:
        free = [s for s in SPOTS if s not in spots and s != "came_from"]
        if free:
            near = rng.choice(monster_ids())
            scenario["nearby"] = [{"spot": rng.choice(free), "id": near,
                                   "hp": rng.randint(1, get_entity_by_id(near)["hp"])}]
    for spot in spots:
        other = random_fighter(rng, "warrior" if rng.random() < 0.3 else None)
        other["spot"] = spot
        scenario["bystanders"].append(other)
    return scenario


def next_step(session: Session, options: dict[str, Any], rng: random.Random,
              tried: set[tuple[str, str]]) -> dict[str, Any]:
    """Answer whatever the engine is waiting for, choosing at random."""
    kind = options["type"]
    if kind == "fight":
        role = options["role"]
        if role is None:
            return {"op": "resolve"}
        if not options["tossed"]:
            return {"op": "toss", "role": role, "dice": [roll(rng), roll(rng)]}

        side = session.graph.current_fight_state.to_dict()[f"{role}_side"]
        offers = [b for row in side["rows"] for b in (row.get("buttons") or []) if b.get("enabled", True)]
        rerolls = sum(1 for s in session.steps if s["op"].startswith("reroll") and s.get("role") == role)
        for button in offers:
            payload = button.get("payload") or {}
            action = button["action"]
            key = (role, button["button_id"])
            if action in ("fight_toggle_skill", "fight_toggle_scroll"):
                if key in tried:
                    continue
                tried.add(key)
                if rng.random() < 0.45:
                    if action == "fight_toggle_skill":
                        return {"op": "skill", "role": role, "id": payload["skill_id"]}
                    return {"op": "scroll", "role": role, "slot": payload["slot_id"]}
            elif rerolls < MAX_REROLLS and rng.random() < 0.25:
                if action == "fight_reroll_die":
                    return {"op": "reroll_die", "role": role, "id": payload["skill_id"],
                            "die": payload["die_index"], "value": roll(rng)}
                return {"op": "reroll_both", "role": role, "id": payload["skill_id"],
                        "dice": [roll(rng), roll(rng)]}
        if options["can_commit"]:
            return {"op": "commit", "role": role}
        return {"op": "resolve"}

    if kind == "fountain":
        spot = rng.choice(options["choices"])
        return {"op": "fountain", "x": spot["x"], "y": spot["y"]}
    if kind == "curse":
        return {"op": "curse", "target": rng.choice(options["targets"])}
    if kind == "poison":
        target = rng.choice([t for t in options["targets"] if t["skills"]])
        return {"op": "poison", "target": target["id"], "skill": rng.choice(target["skills"])}
    if kind == "loot":
        choice = rng.choice(options["choices"])
        return {"op": "loot", "steal_kind": choice["steal_kind"],
                "group": choice.get("group"), "index": choice.get("index")}
    return {"op": "heal", "hp": options["choices"][-1]}


def play_out(session: Session, rng: random.Random, limit: int = 40) -> None:
    tried: set[tuple[str, str]] = set()
    for _ in range(limit):
        options = session.options()
        if options is None or not session.apply(next_step(session, options, rng, tried)):
            return


def summarize(result: dict[str, Any]) -> dict[str, Any]:
    """One line of a results table."""
    scenario = result["scenario"]
    first, last = result["frames"][0]["state"], result["frames"][-1]["state"]
    before = {p["id"]: p for p in first["players"]}
    after = {p["id"]: p for p in last["players"]}
    fight = result["fight"] or {}
    prediction = fight.get("prediction") or {}
    steps = scenario["steps"]
    used = []
    for step in steps:
        if step["op"] == "skill":
            used.append(step["id"])
        elif step["op"] == "scroll":
            who = scenario["hero"]
            if scenario["kind"] == "arena" and step.get("role") == "challenged":
                who = scenario["opponent"]
            used.append(who["scrolls"][int(step["slot"].rsplit("_", 1)[-1])])
        elif step["op"].startswith("reroll"):
            used.append("reroll")
    hero_role = "initiator" if scenario["kind"] == "arena" else "challenged"
    if result["outcome"] is None:
        verdict = "stopped"
    elif result["outcome"] == "draw":
        verdict = "draw"
    else:
        verdict = "won" if result["outcome"] == f"{hero_role}_win" else "lost"
    totals = [prediction.get("challenged_total"), prediction.get("initiator_total")]
    if hero_role == "initiator":
        totals.reverse()
    knocked = after[HERO_ID]["hp"] == 0 or any(s["op"] == "fountain" for s in steps)
    return {
        "kind": scenario["kind"],
        "hero": before[HERO_ID]["name"],
        "hp": [before[HERO_ID]["hp"], after[HERO_ID]["hp"]],
        "against": (scenario["monster"]["id"] if scenario["kind"] == "monster"
                    else before[OPPONENT_ID]["name"]),
        "monster_died": bool(first["monster"]["id"]) and not last["monster"]["id"],
        "totals": totals,                 # hero first
        "verdict": verdict,               # from the hero's side
        "outcome": result["outcome"],
        "used": used,
        "hero_knocked_out": knocked,
        "failed": [c["rule"] for c in result["checks"] if c["status"] == "fail"],
        "finished": result["finished"],
    }


def batch(count: int, seed: int, locks: dict[str, Any], keep: int = 300) -> dict[str, Any]:
    """Play ``count`` random fights. Every fight with a failed rule is kept, plus a sample."""
    rng = random.Random(seed)
    outcomes: dict[str, int] = {}
    findings: dict[str, int] = {}
    rows: list[dict[str, Any]] = []
    flagged: list[dict[str, Any]] = []
    totals = {"fights": 0, "flagged": 0, "monster_died": 0, "hero_knocked_out": 0}

    for number in range(count):
        session = Session(random_scenario(rng, locks))
        play_out(session, rng)
        result = session.result()
        line = summarize(result)
        line["number"] = number
        line["scenario"] = result["scenario"]
        totals["fights"] += 1
        totals["monster_died"] += line["monster_died"]
        totals["hero_knocked_out"] += line["hero_knocked_out"]
        outcomes[line["verdict"]] = outcomes.get(line["verdict"], 0) + 1
        if line["failed"]:
            totals["flagged"] += 1
            for name in line["failed"]:
                # Group by rule, whoever it happened to.
                key = name.split(": ", 1)[-1]
                findings[key] = findings.get(key, 0) + 1
            if len(flagged) < keep:
                flagged.append(line)
        elif len(rows) < keep:
            rows.append(line)

    return {"seed": seed, "totals": totals, "outcomes": outcomes, "findings": findings,
            "rows": (flagged + rows)[:keep]}


def sweep(scenario: dict[str, Any], role: str, seed: int = 1) -> dict[str, Any]:
    """The same fight and the same choices for all 36 rolls of one side."""
    if role not in ("initiator", "challenged"):
        raise ValueError("role must be initiator or challenged")
    base = [s for s in scenario.get("steps") or []
            if s["op"] in ("toss", "skill", "scroll", "commit")]
    if not any(s["op"] == "toss" and s.get("role", "challenged") == role for s in base):
        base.insert(0 if role == "initiator" or scenario["kind"] == "monster" else len(base),
                    {"op": "toss", "role": role, "dice": [1, 1]})
    if scenario["kind"] == "arena":
        # Whatever was not played yet: the initiator first, then the challenged side.
        ordered = []
        for side in ("initiator", "challenged"):
            mine = [s for s in base if s.get("role", "challenged") == side and s["op"] != "commit"]
            if not any(s["op"] == "toss" for s in mine):
                mine.insert(0, {"op": "toss", "role": side, "dice": [3, 3]})
            ordered += mine + [{"op": "commit", "role": side}]
        base = ordered
    else:
        base = [s for s in base if s["op"] != "commit"]

    cells = []
    for first in range(1, 7):
        for second in range(1, 7):
            steps = [dict(s, dice=[first, second])
                     if s["op"] == "toss" and s.get("role", "challenged") == role else dict(s)
                     for s in base]
            session = Session({**scenario, "steps": []})
            for step in steps + [{"op": "resolve"}]:
                if not session.apply(step):
                    break
            play_out(session, random.Random(seed))
            result = session.result()
            line = summarize(result)
            line["dice"] = [first, second]
            line["scenario"] = result["scenario"]
            cells.append(line)
    return {"role": role, "cells": cells}
