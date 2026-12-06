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


def test_gameplay_mutations_attach_participant_token_and_expected_revision():
    js = read("app/static/js/karak_auth.js")
    expected = function_block(js, "withExpectedRevisionHeader")
    gameplay = function_block(js, "isGameScopedGameplayMutation")
    fetch = function_block(js, "karakFetch")

    assert "withParticipantTokenHeader(init)" in fetch
    assert "\\/api\\/games\\/" in gameplay
    assert "\\/game\\/" in gameplay
    assert "X-Karak-Expected-Revision" in expected
    assert "Missing authoritative Karak revision." in expected


def test_gameplay_conflict_and_denial_trigger_one_authoritative_refresh_without_retry():
    auth_js = read("app/static/js/karak_auth.js")
    phase3_js = read("app/static/js/phase3_game.js")
    notify = function_block(auth_js, "notifyGameplayMutationFailure")
    handler = function_block(phase3_js, "handleGameplayMutationFailure")

    assert "response.status !== 409 && response.status !== 403" in notify
    assert "karakHandleGameplayMutationFailure" in notify
    assert "requestGameState({" in handler
    assert "forceFull: true" in handler
    assert "command_conflict" in handler
    assert "command_denied" in handler
    assert "retry" not in handler.lower()


def test_duplicate_gameplay_command_submission_is_centralized():
    js = read("app/static/js/karak_auth.js")
    fetch = function_block(js, "karakFetch")

    assert "const inFlightGameplayMutations = new Set()" in js
    assert "isGameScopedGameplayMutation(input, nextInit)" in fetch
    assert "inFlightGameplayMutations.has(gameplayMutationKey)" in fetch
    assert "Karak command is already in flight." in fetch
    assert "inFlightGameplayMutations.delete(gameplayMutationKey)" in fetch
