from __future__ import annotations

import pytest
from fastapi import HTTPException

from app.engine.fight_models import FightContext, FightParticipantRef, FightSideState, FightState
from app.routers.router_phase3_game import (
    ArenaLootChoiceRequest,
    ArenaOpponentChoiceRequest,
    CurseChoiceRequest,
    FightTossRequest,
    HealingChoiceRequest,
    KoReactionFountainChoiceRequest,
    PoisonChoiceRequest,
)
from app.runtime.projections import project_runtime_state

from tests.test_gameplay_command_authorization_stage3b2a import (
    build_phase3_router,
    create_controlled_multiplayer_in_game,
    endpoint,
)


def _arena_fight_state(*, phase: str = "awaiting_initiator") -> FightState:
    initiator = FightParticipantRef(
        participant_kind="player",
        role="initiator",
        display_name="Host seat",
        player_id=1,
    )
    challenged = FightParticipantRef(
        participant_kind="player",
        role="challenged",
        display_name="Guest seat",
        player_id=2,
    )
    return FightState(
        context=FightContext(
            fight_kind="arena_pvp",
            tile_x=0,
            tile_y=0,
            initiator=initiator,
            challenged=challenged,
        ),
        initiator_side=FightSideState(participant=initiator),
        challenged_side=FightSideState(participant=challenged),
        phase=phase,
    )


def test_ko_reaction_authorized_by_affected_player_owner(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    choose_fountain = endpoint(router, "/api/games/{game_id}/game/ko_reaction/choose_fountain")
    runtime.graph.turn_state.mode = "awaiting_ko_reaction_choice"
    runtime.graph.turn_state.pending_ko_reaction = {
        "affected_player_id": 2,
        "requires_target": "fountain",
    }
    calls = []
    monkeypatch.setattr(
        runtime.graph,
        "resolve_ko_reaction_fountain_choice",
        lambda target_x, target_y: calls.append((target_x, target_y)) or {"status": "ko_resolved"},
    )

    before = runtime.revision
    with pytest.raises(HTTPException) as denied:
        choose_fountain(
            KoReactionFountainChoiceRequest(x=0, y=0),
            access=host_access,
            expected_revision=before,
        )

    assert denied.value.status_code == 403
    assert calls == []
    assert runtime.revision == before

    response = choose_fountain(
        KoReactionFountainChoiceRequest(x=0, y=0),
        access=guest_access,
        expected_revision=before,
    )

    assert response["revision"] == before + 1
    assert calls == [(0, 0)]


def test_ko_reaction_missing_pending_returns_conflict_without_increment():
    services, runtime, _, guest_access = create_controlled_multiplayer_in_game()
    choose_fountain = endpoint(
        build_phase3_router(services),
        "/api/games/{game_id}/game/ko_reaction/choose_fountain",
    )
    before = runtime.revision

    with pytest.raises(HTTPException) as conflict:
        choose_fountain(
            KoReactionFountainChoiceRequest(x=0, y=0),
            access=guest_access,
            expected_revision=before,
        )

    assert conflict.value.status_code == 409
    assert runtime.revision == before


def test_arena_opponent_authorized_by_challenger_and_validated_against_candidates(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    choose_opponent = endpoint(
        build_phase3_router(services),
        "/api/games/{game_id}/game/arena/choose_opponent",
    )
    runtime.graph.turn_state.mode = "awaiting_arena_target_choice"
    runtime.graph.turn_state.pending_arena_pvp = {
        "triggered_by_player_id": 1,
        "eligible_targets": [{"player_id": 2}],
    }
    calls = []
    monkeypatch.setattr(
        runtime.graph,
        "choose_arena_opponent",
        lambda target_player_id: calls.append(target_player_id) or {"status": "arena_started"},
    )

    before = runtime.revision
    with pytest.raises(HTTPException) as denied:
        choose_opponent(
            ArenaOpponentChoiceRequest(target_player_id=2),
            access=guest_access,
            expected_revision=before,
        )
    assert denied.value.status_code == 403
    assert runtime.revision == before

    with pytest.raises(HTTPException) as conflict:
        choose_opponent(
            ArenaOpponentChoiceRequest(target_player_id=99),
            access=host_access,
            expected_revision=before,
        )
    assert conflict.value.status_code == 409
    assert calls == []
    assert runtime.revision == before

    response = choose_opponent(
        ArenaOpponentChoiceRequest(target_player_id=2),
        access=host_access,
        expected_revision=before,
    )
    assert response["revision"] == before + 1
    assert calls == [2]


def test_arena_fight_role_authority_follows_editable_role(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    toss = endpoint(build_phase3_router(services), "/api/games/{game_id}/game/fight/toss")
    runtime.graph.turn_state.mode = "fight"
    runtime.graph.current_fight_state = _arena_fight_state(phase="awaiting_initiator")
    calls = []
    monkeypatch.setattr(
        runtime.graph,
        "toss_current_fight",
        lambda role="challenged": calls.append(role) or {"status": "tossed", "role": role},
    )

    before = runtime.revision
    with pytest.raises(HTTPException) as denied:
        toss(FightTossRequest(role="initiator"), access=guest_access, expected_revision=before)
    assert denied.value.status_code == 403
    assert runtime.revision == before

    response = toss(FightTossRequest(role="initiator"), access=host_access, expected_revision=before)
    assert response["revision"] == before + 1
    assert calls == ["initiator"]

    runtime.graph.current_fight_state = _arena_fight_state(phase="awaiting_challenged")
    with pytest.raises(HTTPException) as conflict:
        toss(FightTossRequest(role="initiator"), access=host_access, expected_revision=runtime.revision)
    assert conflict.value.status_code == 409

    response = toss(FightTossRequest(role="challenged"), access=guest_access, expected_revision=runtime.revision)
    assert response["revision"] == before + 2
    assert calls == ["initiator", "challenged"]


def test_fight_role_entity_side_is_not_mapped_to_player_seat(monkeypatch):
    services, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    toss = endpoint(build_phase3_router(services), "/api/games/{game_id}/game/fight/toss")
    entity = FightParticipantRef(
        participant_kind="entity",
        role="initiator",
        display_name="Rat",
        entity_id="rat",
    )
    challenged = FightParticipantRef(
        participant_kind="player",
        role="challenged",
        display_name="Host seat",
        player_id=1,
    )
    runtime.graph.turn_state.mode = "fight"
    runtime.graph.current_fight_state = FightState(
        context=FightContext(
            fight_kind="arena_pvp",
            tile_x=0,
            tile_y=0,
            initiator=entity,
            challenged=challenged,
        ),
        initiator_side=FightSideState(participant=entity),
        challenged_side=FightSideState(participant=challenged),
        phase="awaiting_initiator",
    )
    monkeypatch.setattr(runtime.graph, "toss_current_fight", lambda role="initiator": {"status": "bad"})

    with pytest.raises(HTTPException) as denied:
        toss(FightTossRequest(role="initiator"), access=host_access, expected_revision=runtime.revision)

    assert denied.value.status_code == 403


def test_arena_loot_authorized_by_winner_and_validated_against_snapshot(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    choose_loot = endpoint(build_phase3_router(services), "/api/games/{game_id}/game/arena/choose_loot")
    runtime.graph.turn_state.mode = "awaiting_arena_loot_choice"
    runtime.graph.turn_state.pending_arena_loot_choice = {
        "winner_player_id": 2,
        "loser_player_id": 1,
        "active_player_id": 1,
        "stealable": {
            "slot_items": [
                {
                    "steal_kind": "slot_item",
                    "source_slot_group": "weapon",
                    "source_slot_index": 0,
                    "item_id": "dagger",
                }
            ],
            "treasure": {"steal_kind": "treasure_value", "value": 10},
        },
    }
    calls = []
    monkeypatch.setattr(
        runtime.graph,
        "choose_arena_loot",
        lambda **kwargs: calls.append(kwargs) or {"status": "loot_resolved"},
    )

    before = runtime.revision
    with pytest.raises(HTTPException) as denied:
        choose_loot(
            ArenaLootChoiceRequest(steal_kind="skip"),
            access=host_access,
            expected_revision=before,
        )
    assert denied.value.status_code == 403
    assert runtime.revision == before

    with pytest.raises(HTTPException) as conflict:
        choose_loot(
            ArenaLootChoiceRequest(
                steal_kind="slot_item",
                source_slot_group="scroll",
                source_slot_index=0,
            ),
            access=guest_access,
            expected_revision=before,
        )
    assert conflict.value.status_code == 409
    assert calls == []
    assert runtime.revision == before

    response = choose_loot(
        ArenaLootChoiceRequest(
            steal_kind="slot_item",
            source_slot_group="weapon",
            source_slot_index=0,
        ),
        access=guest_access,
        expected_revision=before,
    )
    assert response["revision"] == before + 1
    assert calls[0]["steal_kind"] == "slot_item"


def test_projection_special_permissions_align_with_authoritative_roles():
    _, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()

    runtime.graph.turn_state.mode = "awaiting_arena_loot_choice"
    runtime.graph.turn_state.pending_arena_loot_choice = {
        "winner_player_id": 2,
        "loser_player_id": 1,
        "active_player_id": 1,
        "stealable": {"slot_items": [], "treasure": None},
    }
    host_projection = project_runtime_state(host_access)
    guest_projection = project_runtime_state(guest_access)
    assert host_projection["permissions"]["can_choose_arena_loot"] is False
    assert host_projection["permissions"]["pending_owned_player_id"] is None
    assert guest_projection["permissions"]["can_choose_arena_loot"] is True
    assert guest_projection["permissions"]["pending_owned_player_id"] == "p2"
    assert host_projection["game"]["pending"]["details"]["arena_loot_choice"]["redacted"] is True
    assert guest_projection["game"]["pending"]["details"]["arena_loot_choice"]["winner_player_id"] == 2

    runtime.graph.turn_state.mode = "awaiting_ko_reaction_choice"
    runtime.graph.turn_state.pending_arena_loot_choice = None
    runtime.graph.turn_state.pending_ko_reaction = {"affected_player_id": 2}
    assert project_runtime_state(host_access)["permissions"]["can_resolve_ko_reaction"] is False
    assert project_runtime_state(guest_access)["permissions"]["can_resolve_ko_reaction"] is True

    runtime.graph.turn_state.mode = "awaiting_arena_target_choice"
    runtime.graph.turn_state.pending_ko_reaction = None
    runtime.graph.turn_state.pending_arena_pvp = {"triggered_by_player_id": 1}
    assert project_runtime_state(host_access)["permissions"]["can_choose_arena_opponent"] is True
    assert project_runtime_state(guest_access)["permissions"]["can_choose_arena_opponent"] is False

    runtime.graph.turn_state.mode = "fight"
    runtime.graph.turn_state.pending_arena_pvp = None
    runtime.graph.current_fight_state = _arena_fight_state(phase="awaiting_challenged")
    assert project_runtime_state(host_access)["permissions"]["fight_owned_role"] is None
    guest_permissions = project_runtime_state(guest_access)["permissions"]
    assert guest_permissions["can_edit_fight"] is True
    assert guest_permissions["fight_owned_role"] == "challenged"


def test_curse_poison_and_healing_missing_owner_fail_closed_without_increment():
    services, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    curse = endpoint(router, "/api/games/{game_id}/game/curse/choose_target")
    poison = endpoint(router, "/api/games/{game_id}/game/poison/choose_target")
    healing = endpoint(router, "/api/games/{game_id}/game/healing/choose_target")

    runtime.graph.turn_state.mode = "awaiting_curse_choice"
    runtime.graph.turn_state.pending_curse_choice = True
    before = runtime.revision
    with pytest.raises(HTTPException) as curse_denied:
        curse(CurseChoiceRequest(target_player_id=2), access=host_access, expected_revision=before)
    assert curse_denied.value.status_code == 409
    assert runtime.revision == before

    runtime.graph.turn_state.mode = "awaiting_poison_choice"
    runtime.graph.turn_state.pending_curse_choice = None
    runtime.graph.turn_state.pending_poison_choice = {"source": "GiantSnake"}
    with pytest.raises(HTTPException) as poison_denied:
        poison(
            PoisonChoiceRequest(target_player_id=2, target_skill_id="skill_x"),
            access=host_access,
            expected_revision=before,
        )
    assert poison_denied.value.status_code == 409
    assert runtime.revision == before

    runtime.graph.turn_state.mode = "awaiting_heal_choice"
    runtime.graph.turn_state.pending_poison_choice = None
    runtime.graph.turn_state.pending_healing_choice = {"category": "healing"}
    with pytest.raises(HTTPException) as healing_denied:
        healing(HealingChoiceRequest(target_hp=5), access=host_access, expected_revision=before)
    assert healing_denied.value.status_code == 409
    assert runtime.revision == before


def test_curse_poison_and_healing_are_authorized_by_explicit_pending_owner(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    router = build_phase3_router(services)
    curse = endpoint(router, "/api/games/{game_id}/game/curse/choose_target")
    poison = endpoint(router, "/api/games/{game_id}/game/poison/choose_target")
    healing = endpoint(router, "/api/games/{game_id}/game/healing/choose_target")

    runtime.graph.turn_state.mode = "awaiting_curse_choice"
    runtime.graph.turn_state.pending_curse_choice = {"owner_player_id": 2, "category": "curse"}
    curse_calls = []
    monkeypatch.setattr(
        runtime.graph,
        "choose_curse_target",
        lambda target_player_id: curse_calls.append(target_player_id) or {"status": "curse_applied"},
    )
    before = runtime.revision
    with pytest.raises(HTTPException) as curse_denied:
        curse(CurseChoiceRequest(target_player_id=1), access=host_access, expected_revision=before)
    assert curse_denied.value.status_code == 403
    assert runtime.revision == before
    response = curse(CurseChoiceRequest(target_player_id=1), access=guest_access, expected_revision=before)
    assert response["revision"] == before + 1
    assert curse_calls == [1]

    runtime.graph.turn_state.mode = "awaiting_poison_choice"
    runtime.graph.turn_state.pending_poison_choice = {"owner_player_id": 2, "category": "poison"}
    poison_calls = []
    monkeypatch.setattr(
        runtime.graph,
        "choose_poison_target",
        lambda target_player_id, target_skill_id: poison_calls.append((target_player_id, target_skill_id))
        or {"status": "poison_applied"},
    )
    with pytest.raises(HTTPException) as poison_denied:
        poison(
            PoisonChoiceRequest(target_player_id=2, target_skill_id="skill_x"),
            access=host_access,
            expected_revision=runtime.revision,
        )
    assert poison_denied.value.status_code == 403
    response = poison(
        PoisonChoiceRequest(target_player_id=1, target_skill_id="skill_x"),
        access=guest_access,
        expected_revision=runtime.revision,
    )
    assert response["revision"] == before + 2
    assert poison_calls == [(1, "skill_x")]

    runtime.graph.turn_state.mode = "awaiting_heal_choice"
    runtime.graph.turn_state.pending_healing_choice = {"owner_player_id": 2, "category": "healing"}
    healing_calls = []
    monkeypatch.setattr(
        runtime.graph,
        "choose_fountain_heal_target",
        lambda target_hp: healing_calls.append(target_hp) or {"status": "healed"},
    )
    with pytest.raises(HTTPException) as healing_denied:
        healing(HealingChoiceRequest(target_hp=5), access=host_access, expected_revision=runtime.revision)
    assert healing_denied.value.status_code == 403
    response = healing(HealingChoiceRequest(target_hp=5), access=guest_access, expected_revision=runtime.revision)
    assert response["revision"] == before + 3
    assert healing_calls == [5]


def test_curse_poison_and_healing_projection_use_explicit_pending_owner():
    _, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()

    runtime.graph.turn_state.mode = "awaiting_curse_choice"
    runtime.graph.turn_state.pending_curse_choice = {
        "owner_player_id": 2,
        "category": "curse",
        "private_options": ["p1"],
    }
    host_projection = project_runtime_state(host_access)
    guest_projection = project_runtime_state(guest_access)
    assert host_projection["permissions"]["can_resolve_curse_choice"] is False
    assert guest_projection["permissions"]["can_resolve_curse_choice"] is True
    assert guest_projection["permissions"]["can_resolve_pending_choice"] is True
    assert guest_projection["permissions"]["pending_owned_player_id"] == "p2"
    assert host_projection["game"]["pending"]["details"]["curse"]["redacted"] is True
    assert guest_projection["game"]["pending"]["details"]["curse"]["private_options"] == ["p1"]

    runtime.graph.turn_state.mode = "awaiting_poison_choice"
    runtime.graph.turn_state.pending_curse_choice = None
    runtime.graph.turn_state.pending_poison_choice = {
        "owner_player_id": 2,
        "category": "poison",
        "private_options": ["skill_x"],
    }
    assert project_runtime_state(host_access)["permissions"]["can_resolve_poison_choice"] is False
    poison_guest = project_runtime_state(guest_access)
    assert poison_guest["permissions"]["can_resolve_poison_choice"] is True
    assert poison_guest["game"]["pending"]["details"]["poison"]["private_options"] == ["skill_x"]

    runtime.graph.turn_state.mode = "awaiting_heal_choice"
    runtime.graph.turn_state.pending_poison_choice = None
    runtime.graph.turn_state.pending_healing_choice = {
        "owner_player_id": 2,
        "category": "healing",
        "current_hp": 2,
        "max_hp": 5,
    }
    assert project_runtime_state(host_access)["permissions"]["can_resolve_healing_choice"] is False
    healing_guest = project_runtime_state(guest_access)
    assert healing_guest["permissions"]["can_resolve_healing_choice"] is True
    assert healing_guest["game"]["pending"]["details"]["healing"]["current_hp"] == 2


def test_healing_pending_creation_and_resolution_clear_owner_state():
    _, runtime, host_access, _ = create_controlled_multiplayer_in_game()
    runtime.graph.ensure_entrance()
    runtime.graph.players[0].x = 0
    runtime.graph.players[0].y = 0
    runtime.graph.players[0].hp = 2
    runtime.graph.players[0].skills.add("skill_bar_01")

    result = runtime.graph._finalize_current_turn_and_advance(end_cause="manual_end_turn")

    assert result["status"] == "awaiting_heal_choice"
    assert runtime.graph.turn_state.mode == "awaiting_heal_choice"
    assert runtime.graph.turn_state.pending_healing_choice["owner_player_id"] == 1
    assert project_runtime_state(host_access)["permissions"]["can_resolve_healing_choice"] is True

    runtime.graph.choose_fountain_heal_target(5)

    assert runtime.graph.turn_state.pending_healing_choice is None


def test_scout_pocket_command_keeps_active_seat_policy(monkeypatch):
    services, runtime, host_access, guest_access = create_controlled_multiplayer_in_game()
    pull_tile = endpoint(build_phase3_router(services), "/api/games/{game_id}/game/skills/sco_02/pull_tile")
    calls = []
    monkeypatch.setattr(runtime.graph, "scout_pull_tile", lambda: calls.append(True) or {"status": "pulled"})

    before = runtime.revision
    with pytest.raises(HTTPException) as denied:
        pull_tile(access=guest_access, expected_revision=before)

    assert denied.value.status_code == 403
    assert calls == []
    assert runtime.revision == before

    response = pull_tile(access=host_access, expected_revision=before)
    assert response["revision"] == before + 1
    assert calls == [True]
