"""Drive one fight on the real game engine.

A *scenario* is plain JSON: who fights, with what, where others stand, and a list of
*steps* (dice values included). Replaying a scenario builds a fresh DungeonGraph and
calls the same actions the game calls, so the arena never re-implements a rule.

Board used for every fight (F = the fight tile):

        (0,1) second fountain       (2,1) side A
        (0,0) entrance   (1,0) came from   (2,0) F   (3,0) ahead   (4,0) far

The blast of a Poison Bomb reaches the 8 tiles around F. The entrance does not.
"""
from __future__ import annotations

from contextlib import contextmanager
from typing import Any, Optional

import app.engine.fight_sheet_builder as fsb
from app.domain.character_catalog import (
    CHARACTER_CLASSES,
    SKILL_CATALOG,
    get_character_class_resolved_by_profession,
)
from app.domain.game_entities import ITEM_FEATURES, get_entity_by_id
from app.domain.content_loader import load_entity_specs
from app.domain.game_entities import ENTITY_CONTENT_FILES
from app.engine.actions.runtime_actions import CommitFightRoleFreeAction
from app.engine.game_engine import DungeonGraph
from app.engine.runtime import TileNode

HERO_ID = 1
OBSERVER_ID = 9          # takes the turn after the hero, so nobody else gets "recovered"
OPPONENT_ID = 2
FIGHT_TILE = (2, 0)
CAME_FROM = (1, 0)
FAR_TILE = (4, 0)
SPOTS = {"came_from": CAME_FROM, "side_a": (2, 1), "side_b": (2, -1), "ahead": (3, 0)}
TILES = [(1, 0), (2, 0), (2, 1), (2, -1), (3, 0), (4, 0), (0, 1)]
COMBAT_SCROLLS = ("fist", "fireball", "p_bomb")
ALL_DOORS = {"N": True, "E": True, "S": True, "W": True}


class ArenaError(ValueError):
    """The scenario asks for something that cannot be set up or played."""


# ---------------------------------------------------------------- catalog

def monster_ids() -> list[str]:
    specs = load_entity_specs(ENTITY_CONTENT_FILES)
    names = [s["entity_id"] if isinstance(s, dict) and "entity_id" in s else s for s in specs]
    return [n for n in names if "combat" in get_entity_by_id(n)["injury_modes"]]


def hero_name(profession: str) -> str:
    image = get_character_class_resolved_by_profession(profession)["image_path"]
    return image.rsplit("/", 1)[-1].split("-")[0]


def professions() -> list[str]:
    return [c["profession"] for c in CHARACTER_CLASSES if c.get("selectable", True)]


def catalog() -> dict[str, Any]:
    heroes = []
    for profession in professions():
        char = get_character_class_resolved_by_profession(profession)
        heroes.append({
            "profession": profession,
            "label": char["label"],
            "name": hero_name(profession),
            "skills": [
                {"id": s, "name": SKILL_CATALOG[s].get("name") or s,
                 "text": SKILL_CATALOG[s].get("description", ""),
                 "scope": SKILL_CATALOG[s].get("scope")}
                for s in char["skills"]
            ],
        })
    monsters = []
    for entity_id in monster_ids():
        e = get_entity_by_id(entity_id)
        monsters.append({"id": entity_id, "strength": e["strength"], "hp": e["hp"],
                         "loot": e["loot_id"], "sort": e["sort"], "img": e["img_file"]})
    items = {
        item_id: {"type": f["item_type"], "str": f["str_mod"], "img": f["img_file"], "desc": f["desc"]}
        for item_id, f in ITEM_FEATURES.items()
    }
    return {"heroes": heroes, "monsters": monsters, "items": items,
            "combat_scrolls": list(COMBAT_SCROLLS), "spots": list(SPOTS)}


# ---------------------------------------------------------------- fixed dice

@contextmanager
def fixed_dice(values: list[int]):
    """Make the engine roll exactly these values, in this order - in this thread only."""
    queue = [int(v) for v in values]

    def next_die() -> int:
        if not queue:
            raise ArenaError("This step needs more dice values than were given.")
        value = queue.pop(0)
        if not 1 <= value <= 6:
            raise ArenaError(f"A die shows 1 to 6, not {value}.")
        return value

    token = fsb.DICE_SOURCE.set(next_die)
    try:
        yield
    finally:
        fsb.DICE_SOURCE.reset(token)


# ---------------------------------------------------------------- session

def _tile(graph: DungeonGraph, x: int, y: int) -> TileNode:
    graph.add_tile(x, y, TileNode(x=x, y=y, archetype_id="corridor", img_base="x",
                                  tile_type="corridor", doors_base=dict(ALL_DOORS)))
    return graph.get_tile(x, y)


class Session:
    """One fight being played: a fresh engine plus everything that happened so far."""

    def __init__(self, scenario: dict[str, Any]):
        self.scenario = scenario
        self.kind = scenario.get("kind", "monster")
        if self.kind not in ("monster", "arena"):
            raise ArenaError(f"Unknown fight kind: {self.kind}")
        self.roles: dict[int, str] = {}
        self.nearby_tiles: list[tuple[int, int]] = []
        self.graph = DungeonGraph()
        self.steps: list[dict[str, Any]] = []
        self.frames: list[dict[str, Any]] = []
        self.responses: list[dict[str, Any]] = []
        self.error: Optional[dict[str, Any]] = None
        self.last_fight: Optional[dict[str, Any]] = None
        self.outcome: Optional[str] = None
        self.before_resolve: Optional[dict[str, Any]] = None
        self._set_up()

    # ---- setup

    def _set_up(self) -> None:
        scenario, graph = self.scenario, self.graph
        situation = scenario.get("situation") or {}

        cast: list[tuple[int, str, dict[str, Any], tuple[int, int]]] = [
            (HERO_ID, "hero", scenario["hero"], FIGHT_TILE),
            (OBSERVER_ID, "observer", {"profession": "scout"}, (0, 0)),
        ]
        if self.kind == "arena":
            cast.append((OPPONENT_ID, "opponent", scenario["opponent"], FAR_TILE))

        used_spots: set[str] = set()
        for number, other in enumerate(scenario.get("bystanders") or [], start=3):
            spot = other.get("spot", "side_a")
            if spot not in SPOTS or spot in used_spots:
                raise ArenaError("Each bystander needs their own spot.")
            used_spots.add(spot)
            cast.append((number, "bystander", other, SPOTS[spot]))
        if len(cast) > 5:
            raise ArenaError("A game holds at most 5 players: use fewer bystanders.")

        names: dict[int, str] = {}
        for pid, role, who, _ in cast:
            name = "Observer" if role == "observer" else hero_name(who["profession"])
            if name in names.values():          # two of a kind must stay tellable apart
                name = f"{name} {sum(n.split()[0] == name for n in names.values()) + 1}"
            names[pid] = name

        graph.setup_players_from_lobby([
            {"player_id": pid, "profession": who["profession"],
             "display_name": names[pid],
             "skills": get_character_class_resolved_by_profession(who["profession"])["skills"]}
            for pid, role, who, _ in cast
        ])

        for x, y in TILES:
            _tile(graph, x, y)
        graph.get_tile(0, 1).feature = "fountain"
        if situation.get("came_from_fountain"):
            graph.get_tile(*CAME_FROM).feature = "fountain"
        if situation.get("entrance_collapsed"):
            entrance = graph.get_tile(0, 0)
            entrance.feature = None
            entrance.collapse_state = "collapsed"

        for pid, role, who, (x, y) in cast:
            self.roles[pid] = role
            player = graph._find_player_by_player_id(pid)
            player.x, player.y = x, y
            self._equip(player, who)
        graph._sync_compat_player_position()

        turn = graph.turn_state
        turn.actions_left = turn.actions_total - int(situation.get("actions_used", 0))
        turn.last_valid_safe_tile = CAME_FROM
        if situation.get("discovered_now"):
            turn.discovered_tile_coords_this_turn.add(FIGHT_TILE)

        for near in scenario.get("nearby") or []:
            spot = near.get("spot", "ahead")
            if spot not in SPOTS or spot in used_spots:
                raise ArenaError("Each nearby monster needs its own spot.")
            used_spots.add(spot)
            neighbour = graph.get_tile(*SPOTS[spot])
            neighbour.entity_id = near["id"]
            neighbour.entity_hp = int(near.get("hp") or get_entity_by_id(near["id"])["hp"])
            self.nearby_tiles.append(SPOTS[spot])

        tile = graph.get_tile(*FIGHT_TILE)
        if self.kind == "monster":
            monster = scenario["monster"]
            entity = get_entity_by_id(monster["id"])
            tile.entity_id = monster["id"]
            tile.entity_hp = int(monster.get("hp") or entity["hp"])
        else:
            tile.feature = "arena"

        self.frames.append({"label": "Setup", "state": self.snapshot(), "log": []})

        before = self.snapshot()
        if self.kind == "monster":
            graph.start_entity_fight_on_current_tile()
        else:
            turn.pending_arena_pvp = {"triggered_by_player_id": HERO_ID,
                                      "tile_x": FIGHT_TILE[0], "tile_y": FIGHT_TILE[1]}
            graph.set_turn_mode("awaiting_arena_target_choice")
            graph.choose_arena_opponent(OPPONENT_ID)
        self.last_fight = graph.current_fight_state.to_dict()
        self._add_frame("Fight starts", before)

    def _equip(self, player, who: dict[str, Any]) -> None:
        def pad(values, size):
            values = [v or None for v in (values or [])][:size]
            return values + [None] * (size - len(values))

        player.inventory.weapon_slots = pad(who.get("weapons"), 2)
        player.inventory.scroll_slots = pad(who.get("scrolls"), 3)
        player.inventory.key_slots = pad(who.get("keys"), 1)
        player.inventory.treasure = float(who.get("treasure") or 0)
        for item in player.inventory.weapon_slots + player.inventory.scroll_slots + player.inventory.key_slots:
            if item is not None and item not in ITEM_FEATURES:
                raise ArenaError(f"Unknown item: {item}")
        player.set_hp(int(who.get("hp", player.max_hp)))
        player.is_cursed = bool(who.get("cursed"))
        player.poisoned_skill_ids = set(who.get("poisoned") or [])

    # ---- observation

    def snapshot(self) -> dict[str, Any]:
        graph = self.graph
        tile = graph.get_tile(*FIGHT_TILE)
        turn = graph.turn_state
        return {
            "players": [
                {"id": p.player_id, "role": self.roles.get(p.player_id, "?"),
                 "name": p.display_name, "profession": p.profession,
                 "hp": p.hp, "max_hp": p.max_hp, "x": p.x, "y": p.y,
                 "weapons": list(p.inventory.weapon_slots),
                 "scrolls": list(p.inventory.scroll_slots),
                 "keys": list(p.inventory.key_slots),
                 "treasure": p.inventory.treasure,
                 "cursed": p.is_cursed, "poisoned": sorted(p.poisoned_skill_ids)}
                for p in graph.players
            ],
            "monster": {"id": tile.entity_id, "hp": tile.entity_hp if tile.entity_id else None},
            "ground": tile.object_id,
            "nearby": [{"x": x, "y": y, "id": graph.get_tile(x, y).entity_id,
                        "hp": graph.get_tile(x, y).entity_hp if graph.get_tile(x, y).entity_id else None}
                       for x, y in self.nearby_tiles],
            "tiles": [{"x": x, "y": y, "feature": graph.get_tile(x, y).feature}
                      for x, y in [(0, 0)] + TILES],
            "turn": {"mode": turn.mode, "owner": turn.owner_player_id, "nr": turn.turn_nr},
            "kills": len(graph.kill_log),
        }

    def _add_frame(self, label: str, before: dict[str, Any]) -> None:
        after = self.snapshot()
        self.frames.append({"label": label, "state": after, "log": describe_changes(before, after)})

    # ---- choices

    def options(self) -> Optional[dict[str, Any]]:
        """What the engine is waiting for now; None when the fight and its aftermath are over."""
        if self.error:
            return None
        graph, turn = self.graph, self.graph.turn_state
        mode = turn.mode

        if mode == "fight" and graph.current_fight_state is not None:
            fight = graph.current_fight_state.to_dict()
            if self.kind == "monster":
                role = "challenged"
            else:
                role = {"awaiting_initiator": "initiator",
                        "awaiting_challenged": "challenged"}.get(fight["phase"])
            tossed = bool(role) and fight[f"{role}_side"]["dice_state"]["has_been_tossed"]
            return {"type": "fight", "role": role, "tossed": tossed,
                    "can_commit": self.kind == "arena" and bool(role) and tossed,
                    "can_resolve": bool(fight["prediction"]["is_resolvable"])}

        if mode == "awaiting_ko_reaction_choice":
            fountains = [{"x": x, "y": y} for x, y in [(0, 0), (0, 1), CAME_FROM]
                         if graph.get_tile(x, y).feature == "fountain"]
            return {"type": "fountain", "choices": fountains,
                    "player": turn.pending_ko_reaction.get("affected_player_id")}

        if mode == "awaiting_curse_choice":
            return {"type": "curse", "targets": [p.player_id for p in graph.players]}

        if mode == "awaiting_poison_choice":
            return {"type": "poison", "targets": [
                {"id": p.player_id, "skills": sorted(p.skills)} for p in graph.players]}

        if mode == "awaiting_arena_loot_choice":
            stealable = turn.pending_arena_loot_choice["stealable"]
            choices = [{"steal_kind": "skip", "label": "take nothing"}]
            for item in stealable.get("slot_items", []):
                choices.append({"steal_kind": "slot_item", "group": item["source_slot_group"],
                                "index": item["source_slot_index"],
                                "label": f"{item['item_id']} ({item['source_slot_group']})"})
            if (stealable.get("treasure") or {}).get("can_steal"):
                choices.append({"steal_kind": "treasure_value", "label": "treasure"})
            return {"type": "loot", "choices": choices}

        if mode == "awaiting_heal_choice":
            owner = graph.get_active_player()
            return {"type": "heal", "player": owner.player_id,
                    "choices": list(range(1, owner.max_hp + 1))}
        return None

    # ---- playing

    def apply(self, step: dict[str, Any]) -> bool:
        """Play one step on the engine. A refused step is recorded and ends the session."""
        if self.error:
            return False
        graph = self.graph
        op = step.get("op")
        role = step.get("role", "challenged")
        before = self.snapshot()
        response = None
        try:
            if op == "toss":
                with fixed_dice(step["dice"]):
                    graph.toss_current_fight(role=role)
                label = f"{role} rolls {step['dice'][0]} + {step['dice'][1]}"
            elif op == "skill":
                graph.toggle_current_fight_skill(step["id"], role=role)
                label = f"{role} switches {SKILL_CATALOG[step['id']]['name']}"
            elif op == "scroll":
                graph.toggle_current_fight_scroll(step["slot"], role=role)
                label = f"{role} switches {step['slot'].replace('_', ' ')}"
            elif op == "reroll_die":
                with fixed_dice([step["value"]]):
                    graph.reroll_current_fight_die(int(step["die"]), step["id"], role=role)
                label = f"{role} rerolls die {step['die']}: {step['value']}"
            elif op == "reroll_both":
                with fixed_dice(step["dice"]):
                    graph.reroll_current_fight_both_dice(step["id"], role=role)
                label = f"{role} rerolls both: {step['dice'][0]} + {step['dice'][1]}"
            elif op == "commit":
                graph.execute_runtime_action(CommitFightRoleFreeAction(role=role))
                label = f"{role} commits"
            elif op == "resolve":
                if graph.current_fight_state is not None:
                    self.last_fight = graph.current_fight_state.to_dict()
                self.before_resolve = before
                response = graph.resolve_current_fight()
                self.outcome = response.get("outcome")
                self.last_fight = response.get("fight") or self.last_fight
                label = "Resolve"
            elif op == "fountain":
                response = graph.resolve_ko_reaction_fountain_choice(target_x=step["x"], target_y=step["y"])
                label = f"Warrior picks the fountain at ({step['x']},{step['y']})"
            elif op == "curse":
                response = graph.choose_curse_target(step["target"])
                label = "Curse handed out"
            elif op == "poison":
                response = graph.choose_poison_target(step["target"], step["skill"])
                label = "Poison handed out"
            elif op == "loot":
                response = graph.choose_arena_loot(
                    steal_kind=step["steal_kind"], source_slot_group=step.get("group"),
                    source_slot_index=step.get("index"))
                label = "Arena loot chosen"
            elif op == "heal":
                response = graph.choose_fountain_heal_target(int(step["hp"]))
                label = f"Healing to {step['hp']} HP"
            else:
                raise ArenaError(f"Unknown step: {op}")
        except Exception as exc:  # the engine's refusal is a finding, not a crash of the arena
            self.error = {"step": len(self.steps), "op": op, "type": type(exc).__name__,
                          "message": str(exc)}
            return False

        self.steps.append(step)
        if response is not None:
            self.responses.append(response)
        if graph.current_fight_state is not None:
            self.last_fight = graph.current_fight_state.to_dict()
        self._add_frame(label, before)
        return True

    def result(self) -> dict[str, Any]:
        from app.provinggrounds.rules import check

        options = self.options()
        return {
            "scenario": {**self.scenario, "steps": self.steps},
            "frames": self.frames,
            "fight": self.last_fight,
            "outcome": self.outcome,
            "options": options,
            "finished": options is None and self.outcome is not None,
            "error": self.error,
            "checks": check(self),
        }


def describe_changes(before: dict[str, Any], after: dict[str, Any]) -> list[str]:
    """Plain sentences for what one step changed on the board."""
    lines: list[str] = []
    old = {p["id"]: p for p in before["players"]}
    for p in after["players"]:
        o = old[p["id"]]
        who = p["name"]
        if o["hp"] != p["hp"]:
            lines.append(f"{who}: HP {o['hp']} → {p['hp']}")
        if (o["x"], o["y"]) != (p["x"], p["y"]):
            lines.append(f"{who} moves ({o['x']},{o['y']}) → ({p['x']},{p['y']})")
        for key in ("weapons", "scrolls", "keys"):
            for slot, (a, b) in enumerate(zip(o[key], p[key])):
                if a != b:
                    lines.append(f"{who}: {a or 'empty'} → {b or 'empty'} ({key[:-1]} slot {slot + 1})")
        if o["treasure"] != p["treasure"]:
            lines.append(f"{who}: treasure {o['treasure']:g} → {p['treasure']:g}")
        if p["cursed"] and not o["cursed"]:
            lines.append(f"{who} is cursed")
        if o["cursed"] and not p["cursed"]:
            lines.append(f"{who} loses the curse")
        for skill in set(p["poisoned"]) - set(o["poisoned"]):
            lines.append(f"{who}: {SKILL_CATALOG[skill]['name']} is poisoned")
        for skill in set(o["poisoned"]) - set(p["poisoned"]):
            lines.append(f"{who}: {SKILL_CATALOG[skill]['name']} recovers")

    a, b = before["monster"], after["monster"]
    if a["id"] and not b["id"]:
        lines.append(f"{a['id']} dies")
    elif a["id"] and a["hp"] != b["hp"]:
        lines.append(f"{a['id']}: HP {a['hp']} → {b['hp']}")
    for old_near, new_near in zip(before["nearby"], after["nearby"]):
        if old_near["id"] and not new_near["id"]:
            lines.append(f"{old_near['id']} nearby dies")
        elif old_near["hp"] != new_near["hp"]:
            lines.append(f"{old_near['id']} nearby: HP {old_near['hp']} → {new_near['hp']}")
    if after["ground"] and before["ground"] != after["ground"]:
        lines.append(f"{after['ground']} drops on the fight tile")
    if before["turn"]["nr"] != after["turn"]["nr"] or before["turn"]["owner"] != after["turn"]["owner"]:
        lines.append("The turn passes on")
    return lines


def run(scenario: dict[str, Any]) -> dict[str, Any]:
    """Replay a whole scenario and report what happened."""
    session = Session(scenario)
    for step in scenario.get("steps") or []:
        if not session.apply(step):
            break
    return session.result()
