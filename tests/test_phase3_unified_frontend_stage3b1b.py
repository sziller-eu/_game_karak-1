from __future__ import annotations


def read(path: str) -> str:
    return open(path, encoding="utf-8").read()


def function_block(source: str, name: str) -> str:
    marker = f"function {name}"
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


def test_phase3_initial_refresh_uses_unified_state_loader_only():
    js = read("app/static/js/phase3_game.js")
    refresh = function_block(js, "refreshAll")

    assert "requestGameState({" in refresh
    assert "forceFull: true" in refresh
    assert "loadMap()" not in refresh
    assert "loadPlayers()" not in refresh
    assert "loadInventory()" not in refresh
    assert 'gameApi("/fight/state")' not in refresh


def test_phase3_unified_loader_uses_state_endpoint_and_participant_adapter():
    js = read("app/static/js/phase3_game.js")
    loader = function_block(js, "loadGameProjection")

    assert "karakGetGameContext()" in loader
    assert "karakFetch(gameStateApi(query))" in loader
    assert "karakGameStateApiPath(query)" in js
    assert 'gameApi("/map")' not in loader
    assert 'gameApi("/players")' not in loader
    assert 'gameApi("/inventory")' not in loader
    assert 'gameApi("/fight/state")' not in loader


def test_phase3_projection_adapter_updates_legacy_globals_from_one_projection():
    js = read("app/static/js/phase3_game.js")
    adapter = function_block(js, "adaptGameProjection")
    accept = function_block(js, "acceptGameProjection")

    assert "const game = projection?.game || {}" in adapter
    assert "map:" in adapter
    assert "players:" in adapter
    assert "inventory: game.inventory || null" in adapter
    assert "fight: game.fight || null" in adapter
    assert "pending: game.pending || {}" in adapter
    assert "latestGameProjection = projection" in accept
    assert "latestMap = adapted.map" in accept
    assert "latestPlayers = adapted.players" in accept
    assert "latestFight = adapted.fight" in accept
    assert "latestGamePermissions = adapted.permissions" in accept


def test_phase3_revision_ordering_uses_latest_rendered_projection():
    js = read("app/static/js/phase3_game.js")
    accept = function_block(js, "acceptGameProjection")

    assert "latestRenderedRevision" in accept
    assert "incomingRevision < latestRenderedRevision" in accept
    assert "incomingRevision === latestRenderedRevision" in accept
    assert "karakSetLastRevision(incomingRevision)" in accept
    assert "throw new Error(\"Malformed game-state projection revision.\")" in accept


def test_phase3_one_render_entry_point_drives_sections_and_lifecycle():
    js = read("app/static/js/phase3_game.js")
    render = function_block(js, "renderGameProjection")

    assert "handleProjectionLifecycle(projection)" in render
    assert "renderPlayers(adapted.players)" in render
    assert "renderMapVisual()" in render
    assert "renderGround(adapted.inventory)" in render
    assert "renderInventory(adapted.inventory)" in render
    assert "renderFight(adapted.fight)" in render
    assert "renderCurseConfirmArea()" in render
    assert "renderPoisonConfirmArea()" in render
    assert "renderArenaOpponentConfirmArea()" in render
    assert "renderArenaLootConfirmArea()" in render


def test_phase3_lifecycle_routing_uses_top_level_projection():
    js = read("app/static/js/phase3_game.js")
    lifecycle = function_block(js, "handleProjectionLifecycle")

    assert 'lifecycle === "lobby"' in lifecycle
    assert 'karakPath("/phase2")' in lifecycle
    assert 'lifecycle === "results"' in lifecycle
    assert 'karakPath("/phase4")' in lifecycle
    assert 'lifecycle === "closed"' in lifecycle
    assert "karakClearGameContext()" in lifecycle
    assert 'lifecycle === "faulted"' in lifecycle
    assert 'return lifecycle !== "in_game"' in lifecycle


def test_phase3_fight_refresh_and_commands_use_unified_post_command_refresh():
    js = read("app/static/js/phase3_game.js")
    fight_refresh = function_block(js, "fightRefresh")
    fight_toss = function_block(js, "fightToss")
    fight_reroll = function_block(js, "fightRerollDie")
    fight_toggle = function_block(js, "fightToggleSkill")

    assert "await refreshAll()" in fight_refresh
    assert 'gameApi("/fight/state")' not in fight_refresh
    assert "renderFight(data.fight || data)" not in fight_toss
    assert "renderFight(data.fight || data)" not in fight_reroll
    assert "renderFight(data.fight || data)" not in fight_toggle
    assert "await refreshAll()" in fight_toss
    assert "await refreshAll()" in fight_reroll
    assert "await refreshAll()" in fight_toggle


def test_phase3_permissions_apply_to_controls_without_debug_grant():
    js = read("app/static/js/phase3_game.js")
    update = function_block(js, "updateActionAvailability")
    slot = function_block(js, "renderSingleSlotCard")
    fight_rows = function_block(js, "renderFightRows")
    curse = function_block(js, "renderCurseConfirmArea")

    assert "latestGamePermissions" in update
    assert "permissions.can_act !== false" in update
    assert "permissions.can_end_turn !== false" in update
    assert "permissions.can_use_inventory !== false" in update
    assert "permissions.can_resolve_pending_choice !== false" in update
    assert "!canAct || !canStartFight" in update
    assert "!canEndTurn ||" in update
    assert "latestGamePermissions?.can_use_inventory !== false" in slot
    assert "latestGamePermissions?.can_act !== false" in fight_rows
    assert "canResolveCurseChoice()" in curse
    assert "can_view_debug" not in update


def test_phase3_polling_uses_unified_since_revision_without_fragmented_reads():
    js = read("app/static/js/phase3_game.js")
    request_state = function_block(js, "requestGameState")

    assert "setInterval(" not in js
    assert "window.setTimeout" in js
    assert "since_revision=" in js
    assert "loadGameProjection({sinceRevision})" in request_state
    assert 'gameApi("/map")' not in request_state
    assert 'gameApi("/players")' not in request_state
    assert 'gameApi("/inventory")' not in request_state
    assert 'gameApi("/fight/state")' not in request_state


def test_phase3_legacy_read_helpers_retained_but_inactive_for_refresh():
    js = read("app/static/js/phase3_game.js")

    assert "async function loadMap()" in js
    assert "async function loadPlayers()" in js
    assert "async function loadInventory()" in js
    assert 'gameApi("/map")' in function_block(js, "loadMap")
    assert 'gameApi("/players")' in function_block(js, "loadPlayers")
    assert 'gameApi("/inventory")' in function_block(js, "loadInventory")
    assert function_block(js, "refreshAll").count("requestGameState({") == 1


def test_phase3_asset_versioning_and_shmc_cleanup_unchanged():
    html = read("app/templates/phase3_game.html")

    assert "phase3_game.js?v={{ karak_asset_version }}" in html
    assert "phase3_game.css?v={{ karak_asset_version }}" in html
    assert "karak_auth.js?v={{ karak_asset_version }}" in html
    assert "karak_game_context.js?v={{ karak_asset_version }}" in html
    assert "{% if karak_include_shmc_auth_script %}" in html
    assert '<script src="/js/shmc_auth.js"></script>' in html
