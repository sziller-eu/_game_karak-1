from __future__ import annotations

from tests.test_phase3_unified_frontend_stage3b1b import function_block, read


def exact_function_block(source: str, name: str) -> str:
    marker = f"function {name}("
    start = source.index(marker)
    signature_end = source.index(")", start)
    brace = source.index("{", signature_end)
    depth = 0
    for idx in range(brace, len(source)):
        if source[idx] == "{":
            depth += 1
        elif source[idx] == "}":
            depth -= 1
            if depth == 0:
                return source[start : idx + 1]
    raise AssertionError(f"Function block not closed: {name}")


def test_special_pending_controls_use_specific_projected_permissions():
    js = read("app/static/js/phase3_game.js")

    assert "function canResolveKoReaction()" in js
    assert "function canResolveCurseChoice()" in js
    assert "function canResolvePoisonChoice()" in js
    assert "function canResolveHealingChoice()" in js
    assert "function canChooseArenaOpponent()" in js
    assert "function canChooseArenaLoot()" in js
    assert "function canEditFightRole" in js

    curse = function_block(js, "renderCurseConfirmArea")
    poison = function_block(js, "renderPoisonConfirmArea")
    arena_opponent = function_block(js, "renderArenaOpponentConfirmArea")
    arena_loot = function_block(js, "renderArenaLootConfirmArea")
    update = function_block(js, "updateActionAvailability")

    assert "canResolveCurseChoice()" in curse
    assert "canResolvePoisonChoice()" in poison
    assert "canResolveHealingChoice()" in js
    assert "canChooseArenaOpponent()" in arena_opponent
    assert "canChooseArenaLoot()" in arena_loot
    assert "isAwaitingKoReaction && canResolveKoReaction()" in update


def test_fight_controls_use_projected_fight_role_permission():
    js = read("app/static/js/phase3_game.js")
    fight_rows = function_block(js, "renderFightRows")
    fight_side = function_block(js, "renderFightSide")
    fight = exact_function_block(js, "renderFight")

    assert "canEditFightRole(roleArg)" in fight_rows
    assert "canEditFightRole(role)" in fight_side
    assert "canEditCurrentRole" in fight
    assert "canCommitEditableRole" in fight
    assert "latestGamePermissions?.can_act !== false" in fight


def test_arena_loot_mini_inventory_is_clickable_only_for_projected_winner_owner():
    js = read("app/static/js/phase3_game.js")
    mini_row = function_block(js, "renderMiniInventoryColumnRow")
    mini_slot = function_block(js, "renderMiniInventorySlot")

    assert "canChooseArenaLoot()" in mini_row
    assert "canChooseArenaLoot()" in mini_slot


def test_special_commands_continue_using_centralized_transport_and_refresh():
    js = read("app/static/js/phase3_game.js")
    ko_block = function_block(js, "confirmTeleport")
    arena_opponent = function_block(js, "chooseArenaOpponent")
    arena_loot = exact_function_block(js, "chooseArenaLoot")
    fight_toss = function_block(js, "fightToss")

    assert 'karakFetch(gameApi("/ko_reaction/choose_fountain")' in ko_block
    assert 'karakFetch(gameApi("/arena/choose_opponent")' in arena_opponent
    assert 'karakFetch(gameApi("/arena/choose_loot")' in arena_loot
    assert 'karakFetch(gameApi("/fight/toss")' in fight_toss
    assert "await refreshAll()" in arena_opponent
    assert "await refreshAll()" in arena_loot
    assert "await refreshAll()" in fight_toss
