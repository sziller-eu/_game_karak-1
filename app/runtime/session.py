from __future__ import annotations

from collections.abc import Callable
from contextvars import ContextVar
from dataclasses import dataclass
from typing import TypeVar

from fastapi import Header, HTTPException

from app.runtime.game_runtime import GameLifecycle, GameRuntime, Participant
from app.runtime.registry import InMemoryGameRuntimeRegistry

PARTICIPANT_TOKEN_HEADER = "X-Karak-Participant-Token"
EXPECTED_REVISION_HEADER = "X-Karak-Expected-Revision"

T = TypeVar("T")

_CURRENT_ACCESS: ContextVar["RuntimeAccess | None"] = ContextVar(
    "karak_current_runtime_access",
    default=None,
)

MUTATING_GRAPH_METHODS = {
    "activate_ground_object",
    "choose_arena_loot",
    "choose_arena_opponent",
    "choose_curse_target",
    "choose_fountain_heal_target",
    "choose_poison_target",
    "commit_current_fight_role",
    "confirm_entity_candidate",
    "confirm_tile",
    "continue_after_item_pickup",
    "draw_entity_choices",
    "finish_item_pickup",
    "insert_dungeon_actor_after_active_player",
    "item_to_slot",
    "move",
    "pickup_ground_treasure",
    "place_pocket_tile",
    "redraw_entity_candidate",
    "repair_players_on_missing_tiles",
    "reroll_current_fight_both_dice",
    "reroll_current_fight_die",
    "request_end_turn",
    "reset_world",
    "resolve_current_fight",
    "resolve_ko_reaction_fountain_choice",
    "rotate_pending_tile",
    "scout_pull_tile",
    "select_pocket_tile",
    "set_active_player_by_player_id",
    "set_skill_ui_value",
    "setup_players_from_lobby",
    "start_entity_fight_on_current_tile",
    "teleport_battlemage_to_entity_tile",
    "teleport_beasthunter_to_player",
    "teleport_player",
    "teleport_warlock_swap_player",
    "toggle_current_fight_scroll",
    "toggle_current_fight_skill",
    "toggle_skill_ui",
    "toss_current_fight",
    "use_inventory_item",
}


@dataclass(frozen=True)
class RuntimeAccess:
    """Resolved game runtime and participant for one game-scoped request."""

    runtime: GameRuntime
    participant: Participant


class RevisionConflict(HTTPException):
    """HTTP conflict raised when a mutation uses a stale or future revision."""

    def __init__(self, *, current_revision: int) -> None:
        super().__init__(
            status_code=409,
            detail={
                "message": "Karak expected revision does not match current runtime revision.",
                "current_revision": current_revision,
            },
        )
        self.current_revision = current_revision


def participant_token_header(
    x_karak_participant_token: str | None = Header(default=None, alias=PARTICIPANT_TOKEN_HEADER),
) -> str:
    token = (x_karak_participant_token or "").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing Karak participant token.")
    return token


def expected_revision_header(
    x_karak_expected_revision: str | None = Header(default=None, alias=EXPECTED_REVISION_HEADER),
) -> int:
    value = (x_karak_expected_revision or "").strip()
    if not value:
        raise HTTPException(status_code=428, detail="Missing Karak expected revision.")
    try:
        revision = int(value)
    except ValueError as exc:
        raise HTTPException(status_code=400, detail="Malformed Karak expected revision.") from exc
    if revision < 0:
        raise HTTPException(status_code=400, detail="Malformed Karak expected revision.")
    return revision


def resolve_runtime_access(
    *,
    registry: InMemoryGameRuntimeRegistry,
    game_id: str,
    participant_token: str,
) -> RuntimeAccess:
    try:
        runtime = registry.get(game_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail="Game runtime not found.") from exc

    resolution = runtime.resolve_credential(participant_token)
    if resolution is None:
        raise HTTPException(status_code=403, detail="Invalid Karak participant token for this game.")

    return RuntimeAccess(runtime=runtime, participant=resolution.participant)


def bind_runtime_access(
    *,
    registry: InMemoryGameRuntimeRegistry,
    game_id: str,
    participant_token: str,
) -> RuntimeAccess:
    access = resolve_runtime_access(
        registry=registry,
        game_id=game_id,
        participant_token=participant_token,
    )
    _CURRENT_ACCESS.set(access)
    return access


def current_runtime_access() -> RuntimeAccess:
    access = _CURRENT_ACCESS.get()
    if access is None:
        raise RuntimeError("No Karak runtime is bound to the current request.")
    return access


def require_host(access: RuntimeAccess) -> None:
    if access.participant.participant_id != access.runtime.host_participant_id:
        raise HTTPException(status_code=403, detail="Game host authority required.")


def run_runtime_mutation(
    *,
    runtime: GameRuntime,
    command_name: str,
    operation: Callable[[], T],
    fault_on_exception: bool = False,
    expected_revision: int | None = None,
    require_expected_revision: bool = False,
    required_lifecycle: GameLifecycle | None = None,
) -> T:
    with runtime.lock:
        if runtime.lifecycle is GameLifecycle.FAULTED:
            raise HTTPException(status_code=409, detail="Game runtime is faulted.")
        if required_lifecycle is not None and runtime.lifecycle is not required_lifecycle:
            raise HTTPException(
                status_code=409,
                detail=f"Game runtime must be {required_lifecycle.value} for this command.",
            )
        if require_expected_revision and expected_revision is None:
            raise HTTPException(status_code=428, detail="Missing Karak expected revision.")
        if expected_revision is not None and not isinstance(expected_revision, int):
            raise HTTPException(status_code=400, detail="Malformed Karak expected revision.")
        if expected_revision is not None and expected_revision != runtime.revision:
            raise RevisionConflict(current_revision=runtime.revision)
        try:
            result = operation()
        except HTTPException:
            raise
        except ValueError:
            raise
        except Exception as exc:
            if fault_on_exception:
                runtime.mark_faulted(category=command_name, message=str(exc))
                runtime.increment_revision()
            raise
        runtime.increment_revision()
        return result


class RuntimeGraphProxy:
    """Request-local proxy that exposes the resolved runtime's DungeonGraph."""

    def __init__(self, access: RuntimeAccess | None = None) -> None:
        self._access = access

    @property
    def access(self) -> RuntimeAccess:
        return self._access or current_runtime_access()

    def __getattr__(self, name: str):
        access = self.access
        target = getattr(access.runtime.graph, name)
        if name not in MUTATING_GRAPH_METHODS or not callable(target):
            return target

        def mutating_call(*args, **kwargs):
            return run_runtime_mutation(
                runtime=access.runtime,
                command_name=f"graph.{name}",
                operation=lambda: target(*args, **kwargs),
                fault_on_exception=True,
            )

        return mutating_call

    def __setattr__(self, name: str, value) -> None:
        if name == "_access":
            super().__setattr__(name, value)
            return
        setattr(self.access.runtime.graph, name, value)
