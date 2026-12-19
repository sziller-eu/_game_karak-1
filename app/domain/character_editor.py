"""
The character editor's rules: which two skills may make a custom hero.

Skills sit on two axes, both read from SKILL_CATALOG: the type (``scope``: fight or
movement) and the value (1 or 2 points).
"""

from __future__ import annotations

from app.core.config import CHARACTER_EDITOR_RULES
from app.domain.character_catalog import CHARACTER_CLASSES, SKILL_CATALOG

# The looks of the one hero whose skills the players choose; a game has one of them.
CUSTOM_PROFESSIONS = ("samurai", "demonhuntress")

SCOPE_LABELS = {"combat": "Fight", "move": "Movement"}


def custom_hero_entry(profession: str, skill_ids: list[str]) -> dict:
    """The catalog entry of one custom look, carrying the chosen skills."""
    if profession not in CUSTOM_PROFESSIONS:
        raise ValueError(f"Unknown custom hero: {profession}.")
    entry = next(c for c in CHARACTER_CLASSES if c["profession"] == profession)
    return {**entry, "skills": list(skill_ids)}


def check_custom_skills(skill_ids: list[str]) -> list[str]:
    """Return the skills, fight skill first, or raise ValueError naming the broken rule."""
    rules = CHARACTER_EDITOR_RULES
    chosen = list(skill_ids)

    unknown = [skill for skill in chosen if skill not in SKILL_CATALOG]
    if unknown:
        raise ValueError(f"Unknown skill: {', '.join(unknown)}.")
    if len(set(chosen)) != len(chosen):
        raise ValueError("A skill can only be picked once.")
    if len(chosen) != rules["number_of_skills"]:
        raise ValueError(f"Pick exactly {rules['number_of_skills']} skills.")

    for scope, label in SCOPE_LABELS.items():
        if sum(SKILL_CATALOG[s]["scope"] == scope for s in chosen) > rules["max_per_scope"]:
            raise ValueError(f"Pick at most {rules['max_per_scope']} {label.lower()} skill.")

    points = sum(SKILL_CATALOG[s]["value"] for s in chosen)
    if points > rules["max_points"]:
        raise ValueError(f"{points} points picked; the limit is {rules['max_points']}.")

    return sorted(chosen, key=lambda s: list(SCOPE_LABELS).index(SKILL_CATALOG[s]["scope"]))


def editor_catalog() -> dict:
    """Everything the editor screen draws: the rules, the axes and every skill."""
    owners = {
        skill: entry["label"]
        for entry in CHARACTER_CLASSES if entry.get("selectable")
        for skill in entry["skills"]
    }
    return {
        "rules": dict(CHARACTER_EDITOR_RULES),
        "scopes": dict(SCOPE_LABELS),
        "looks": [custom_hero_entry(profession, []) for profession in CUSTOM_PROFESSIONS],
        "skills": [
            {"skill_id": skill_id,
             "name": meta["name"],
             "description": meta.get("description", ""),
             "scope": meta["scope"],
             "points": meta["value"],
             "hero": owners.get(skill_id)}
            for skill_id, meta in SKILL_CATALOG.items()
        ],
    }
