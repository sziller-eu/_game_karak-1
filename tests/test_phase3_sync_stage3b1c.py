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


def test_phase3_sync_controller_owns_one_timer_and_inflight_state():
    js = read("app/static/js/phase3_game.js")

    assert "const GAME_POLL_INTERVAL_MS = 1000" in js
    assert "const GAME_POLL_HIDDEN_INTERVAL_MS" in js
    assert "const GAME_POLL_MAX_BACKOFF_MS" in js
    assert "let gameSyncTimer = null" in js
    assert "let gameSyncInFlight = null" in js
    assert "let gameSyncQueuedExplicitRefresh = false" in js
    assert "let gameSyncStopped = true" in js
    assert "let gameSyncFailureCount = 0" in js
    assert "function startGameSynchronization()" in js
    assert "function stopGameSynchronization()" in js


def test_phase3_sync_initializes_once_and_initial_request_omits_since_revision():
    js = read("app/static/js/phase3_game.js")
    start = function_block(js, "startGameSynchronization")
    request = function_block(js, "requestGameState")

    assert "if (!gameSyncStopped)" in start
    assert "forceFull: true" in start
    assert "initial: true" in start
    assert "scheduleNextGamePoll()" in start
    assert "forceFull || initial || acceptedRevision === null" in request
    assert "sinceRevision = null" in function_block(js, "loadGameProjection")


def test_phase3_poll_uses_since_revision_and_unified_state_endpoint_only():
    js = read("app/static/js/phase3_game.js")
    loader = function_block(js, "loadGameProjection")
    request = function_block(js, "requestGameState")

    assert "since_revision=" in loader
    assert "karakFetch(gameStateApi(query))" in loader
    assert "loadGameProjection({sinceRevision})" in request
    assert 'gameApi("/map")' not in request
    assert 'gameApi("/players")' not in request
    assert 'gameApi("/inventory")' not in request
    assert 'gameApi("/fight/state")' not in request


def test_phase3_204_preserves_projection_and_revision():
    js = read("app/static/js/phase3_game.js")
    loader = function_block(js, "loadGameProjection")
    request = function_block(js, "requestGameState")

    assert "if (r.status === 204)" in loader
    assert "return null" in loader
    assert "if (projection === null)" in request
    no_content_branch = request.split("if (projection === null)", 1)[1].split("}", 1)[0]
    assert "acceptGameProjection" not in no_content_branch
    assert "karakSetLastRevision" not in no_content_branch


def test_phase3_inflight_requests_do_not_overlap_and_explicit_refresh_is_queued():
    js = read("app/static/js/phase3_game.js")
    request = function_block(js, "requestGameState")

    assert "if (gameSyncInFlight)" in request
    assert "gameSyncQueuedExplicitRefresh = true" in request
    assert "return gameSyncInFlight" in request
    assert "gameSyncInFlight = null" in request
    assert "if (!gameSyncStopped && gameSyncQueuedExplicitRefresh)" in request
    assert 'reason: "queued_explicit"' in request
    assert "clearGameSyncTimer()" in request


def test_phase3_backoff_and_visibility_are_centralized():
    js = read("app/static/js/phase3_game.js")
    delay = function_block(js, "currentGamePollDelay")
    failure = function_block(js, "handleGameStateLoadFailure")
    visibility = function_block(js, "handleGameVisibilityChange")

    assert "GAME_POLL_INTERVAL_MS * (2 ** gameSyncFailureCount)" in delay
    assert "Math.min(GAME_POLL_MAX_BACKOFF_MS" in delay
    assert "document.hidden ? GAME_POLL_HIDDEN_INTERVAL_MS : GAME_POLL_INTERVAL_MS" in delay
    assert "gameSyncFailureCount += 1" in failure
    assert "scheduleNextGamePoll()" in failure
    assert "document.hidden" in visibility
    assert "GAME_POLL_HIDDEN_INTERVAL_MS" in visibility
    assert 'reason: "visible"' in visibility


def test_phase3_lifecycle_stop_and_context_cleanup_policy():
    js = read("app/static/js/phase3_game.js")
    lifecycle = function_block(js, "handleProjectionLifecycle")
    failure = function_block(js, "handleGameStateLoadFailure")
    stop = function_block(js, "stopGameSynchronization")

    assert "stopGameSynchronization()" in lifecycle
    assert 'lifecycle === "lobby"' in lifecycle
    assert 'lifecycle === "results"' in lifecycle
    assert 'lifecycle === "faulted"' in lifecycle
    assert 'lifecycle === "closed"' in lifecycle
    assert "karakClearGameContext()" in lifecycle
    assert "status === 401 || status === 403 || status === 404" in failure
    assert "karakClearGameContext()" in failure
    assert "gameSyncStopped = true" in stop
    assert "clearGameSyncTimer()" in stop


def test_phase3_entry_and_disposal_hooks_are_installed_once():
    js = read("app/static/js/phase3_game.js")

    assert 'document.addEventListener("visibilitychange", handleGameVisibilityChange)' in js
    assert 'window.addEventListener("beforeunload", stopGameSynchronization)' in js
    assert "startGameSynchronization();" in js
    assert "refreshAll();" not in js.rsplit("if (karakRequireShmcLogin()", 1)[1]


def test_phase3_refresh_all_and_manual_fight_refresh_delegate_to_controller():
    js = read("app/static/js/phase3_game.js")
    refresh = function_block(js, "refreshAll")
    fight_refresh = function_block(js, "fightRefresh")

    assert "requestGameState({" in refresh
    assert "forceFull: true" in refresh
    assert "explicit: true" in refresh
    assert "await refreshAll()" in fight_refresh
    assert 'gameApi("/fight/state")' not in fight_refresh


def test_phase3_no_fragmented_reads_from_sync_controller_or_refresh():
    js = read("app/static/js/phase3_game.js")
    request = function_block(js, "requestGameState")
    refresh = function_block(js, "refreshAll")

    for block in (request, refresh):
        assert 'gameApi("/map")' not in block
        assert 'gameApi("/players")' not in block
        assert 'gameApi("/inventory")' not in block
        assert 'gameApi("/fight/state")' not in block


def test_phase3_assets_and_shmc_cleanup_status_are_unchanged():
    html = read("app/templates/phase3_game.html")

    assert "phase3_game.js?v={{ karak_asset_version }}" in html
    assert "phase3_game.css?v={{ karak_asset_version }}" in html
    assert "karak_auth.js?v={{ karak_asset_version }}" in html
    assert "karak_game_context.js?v={{ karak_asset_version }}" in html
    assert "{% if karak_include_shmc_auth_script %}" in html
    assert '<script src="/js/shmc_auth.js"></script>' in html


def test_runtime_mutation_registry_covers_projected_gameplay_commands():
    session = read("app/runtime/session.py")

    for method_name in [
        "move",
        "rotate_pending_tile",
        "confirm_tile",
        "confirm_entity_candidate",
        "redraw_entity_candidate",
        "item_to_slot",
        "use_inventory_item",
        "pickup_ground_treasure",
        "activate_ground_object",
        "toggle_skill_ui",
        "set_skill_ui_value",
        "scout_pull_tile",
        "start_entity_fight_on_current_tile",
        "toss_current_fight",
        "reroll_current_fight_die",
        "reroll_current_fight_both_dice",
        "toggle_current_fight_scroll",
        "toggle_current_fight_skill",
        "commit_current_fight_role",
        "resolve_current_fight",
        "choose_arena_opponent",
        "choose_arena_loot",
        "choose_curse_target",
        "choose_poison_target",
        "choose_fountain_heal_target",
        "resolve_ko_reaction_fountain_choice",
        "request_end_turn",
        "reset_world",
    ]:
        assert f'"{method_name}"' in session
