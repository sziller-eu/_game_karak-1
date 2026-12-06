from __future__ import annotations

import threading

import pytest

from app.engine.game_engine import DungeonGraph
from app.runtime import (
    GameLifecycle,
    GameRuntime,
    InMemoryGameRuntimeRegistry,
    create_hotseat_runtime,
)


def test_two_runtimes_receive_distinct_game_ids_and_graphs():
    runtime_a, _ = GameRuntime.create(host_display_name="Host A")
    runtime_b, _ = GameRuntime.create(host_display_name="Host B")

    assert runtime_a.game_id != runtime_b.game_id
    assert runtime_a.graph is not runtime_b.graph
    assert isinstance(runtime_a.graph, DungeonGraph)
    assert isinstance(runtime_b.graph, DungeonGraph)


def test_mutating_one_graph_does_not_affect_the_other():
    runtime_a, _ = GameRuntime.create(host_display_name="Host A")
    runtime_b, _ = GameRuntime.create(host_display_name="Host B")

    runtime_a.graph.game_over = True
    runtime_a.graph.kill_log.append({"entity_id": "Dragon"})

    assert runtime_b.graph.game_over is False
    assert runtime_b.graph.kill_log == []


def test_runtime_locks_are_distinct():
    runtime_a, _ = GameRuntime.create(host_display_name="Host A")
    runtime_b, _ = GameRuntime.create(host_display_name="Host B")

    assert runtime_a.lock is not runtime_b.lock
    assert isinstance(runtime_a.lock, type(threading.Lock()))
    assert not isinstance(runtime_a.lock, type(threading.RLock()))


def test_participants_are_scoped_to_one_game():
    runtime_a, _ = GameRuntime.create(host_display_name="Host A")
    runtime_b, _ = GameRuntime.create(host_display_name="Host B")

    participant_a, _ = runtime_a.add_participant(display_name="Guest A")
    participant_b, _ = runtime_b.add_participant(display_name="Guest B")

    assert participant_a.participant_id in runtime_a.participants
    assert participant_a.participant_id not in runtime_b.participants
    assert participant_b.participant_id in runtime_b.participants
    assert participant_b.participant_id not in runtime_a.participants


def test_one_participant_can_own_several_seats():
    runtime, _ = GameRuntime.create(host_display_name="Host")

    runtime.assign_seat(player_id="p1", participant_id=runtime.host_participant_id)
    runtime.assign_seat(player_id="p2", participant_id=runtime.host_participant_id)

    assert runtime.seat_ownership.seats_owned_by(runtime.host_participant_id) == ["p1", "p2"]
    assert runtime.participants[runtime.host_participant_id].owned_player_ids == {"p1", "p2"}


def test_seat_cannot_be_assigned_to_unknown_participant():
    runtime, _ = GameRuntime.create(host_display_name="Host")

    with pytest.raises(ValueError, match="unknown participant"):
        runtime.assign_seat(player_id="p1", participant_id="missing")


def test_seat_reassignment_requires_explicit_api():
    runtime, _ = GameRuntime.create(host_display_name="Host")
    participant, _ = runtime.add_participant(display_name="Guest")

    runtime.assign_seat(player_id="p1", participant_id=runtime.host_participant_id)

    with pytest.raises(ValueError, match="already assigned"):
        runtime.assign_seat(player_id="p1", participant_id=participant.participant_id)

    runtime.reassign_seat(player_id="p1", participant_id=participant.participant_id)

    assert runtime.seat_ownership.owner_of("p1") == participant.participant_id
    assert runtime.participants[runtime.host_participant_id].owned_player_ids == set()
    assert runtime.participants[participant.participant_id].owned_player_ids == {"p1"}


def test_host_participant_belongs_to_game():
    runtime, _ = GameRuntime.create(host_display_name="Host")

    assert runtime.host_participant_id in runtime.participants
    assert runtime.participants[runtime.host_participant_id].is_host is True


def test_participant_credentials_are_random_distinct_and_resolve():
    runtime, host_credential = GameRuntime.create(host_display_name="Host")
    participant, participant_credential = runtime.add_participant(display_name="Guest")

    assert host_credential != participant_credential

    resolution = runtime.resolve_credential(participant_credential)

    assert resolution is not None
    assert resolution.participant_id == participant.participant_id
    assert resolution.participant is participant


def test_raw_credentials_are_not_in_safe_runtime_state():
    runtime, host_credential = GameRuntime.create(host_display_name="Host")
    _, participant_credential = runtime.add_participant(display_name="Guest")

    safe_state = runtime.to_safe_state()
    rendered = repr(safe_state)

    assert host_credential not in rendered
    assert participant_credential not in rendered
    assert "credential_digest" not in rendered


def test_incorrect_credential_does_not_resolve():
    runtime, _ = GameRuntime.create(host_display_name="Host")

    assert runtime.resolve_credential("not-the-credential") is None


def test_registry_rejects_duplicate_game_ids():
    registry = InMemoryGameRuntimeRegistry()
    runtime, _ = GameRuntime.create(host_display_name="Host", game_id="fixed-game")

    registry.register(runtime)

    duplicate, _ = GameRuntime.create(host_display_name="Other", game_id="fixed-game")
    with pytest.raises(ValueError, match="already registered"):
        registry.register(duplicate)


def test_removing_one_runtime_does_not_affect_another():
    registry = InMemoryGameRuntimeRegistry()
    runtime_a, _ = registry.create_runtime(host_display_name="Host A")
    runtime_b, _ = registry.create_runtime(host_display_name="Host B")

    removed = registry.remove(runtime_a.game_id)

    assert removed is runtime_a
    assert removed.lifecycle is GameLifecycle.CLOSED
    assert not registry.exists(runtime_a.game_id)
    assert registry.exists(runtime_b.game_id)
    assert registry.get(runtime_b.game_id) is runtime_b


def test_revision_starts_at_zero_and_is_monotonic():
    runtime, _ = GameRuntime.create(host_display_name="Host")

    assert runtime.revision == 0
    assert runtime.increment_revision() == 1
    assert runtime.increment_revision() == 2


def test_runtime_can_transition_to_faulted_without_exposing_credentials():
    runtime, host_credential = GameRuntime.create(host_display_name="Host")

    fault = runtime.mark_faulted(
        category="move",
        message=f"Invalid move. credential={host_credential}",
    )

    assert runtime.lifecycle is GameLifecycle.FAULTED
    assert fault.category == "move"
    assert fault.revision == runtime.revision
    assert host_credential not in fault.message
    assert "[redacted]" in fault.message
    assert host_credential not in repr(runtime.to_safe_summary())


def test_hotseat_factory_creates_one_host_owning_all_supplied_seats():
    runtime, credential = create_hotseat_runtime(
        host_display_name="Local Admin",
        player_ids=["p1", "p2", "p3"],
    )

    assert credential
    assert len(runtime.participants) == 1
    assert runtime.host_participant_id in runtime.participants
    assert runtime.participants[runtime.host_participant_id].is_host is True
    assert runtime.seat_ownership.seats_owned_by(runtime.host_participant_id) == [
        "p1",
        "p2",
        "p3",
    ]
