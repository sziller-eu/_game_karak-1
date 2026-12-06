from __future__ import annotations

import secrets
import threading
from dataclasses import dataclass

from app.runtime.game_runtime import GameLifecycle, GameRuntime, ParticipationMode, normalize_room_name


ROOM_CODE_ALPHABET = "23456789ABCDEFGHJKLMNPQRSTUVWXYZ"
ROOM_CODE_LENGTH = 6


def normalize_room_code(room_code: str) -> str:
    """Normalize user-entered room codes for lookup."""

    return "".join(
        ch
        for ch in str(room_code or "").upper()
        if ch in ROOM_CODE_ALPHABET
    )


def generate_room_code(*, length: int = ROOM_CODE_LENGTH) -> str:
    """Generate a human-friendly room code using cryptographic randomness."""

    return "".join(secrets.choice(ROOM_CODE_ALPHABET) for _ in range(length))


@dataclass(frozen=True)
class RuntimeSummary:
    """Safe administrative/test summary for one runtime registry entry."""

    game_id: str
    lifecycle: GameLifecycle
    participant_count: int
    revision: int
    participation_mode: ParticipationMode
    room_code: str | None = None

    def to_dict(self) -> dict:
        return {
            "game_id": self.game_id,
            "lifecycle": self.lifecycle.value,
            "participation_mode": self.participation_mode.value,
            "room_code": self.room_code,
            "participant_count": self.participant_count,
            "revision": self.revision,
        }


class InMemoryGameRuntimeRegistry:
    """Thread-safe process-local registry of game runtimes."""

    def __init__(self) -> None:
        self._runtimes: dict[str, GameRuntime] = {}
        self._room_code_to_game_id: dict[str, str] = {}
        self._lock = threading.Lock()

    def register(self, runtime: GameRuntime, *, room_code: str | None = None) -> GameRuntime:
        with self._lock:
            if runtime.game_id in self._runtimes:
                raise ValueError(f"Runtime already registered: {runtime.game_id}")
            if runtime.room_name:
                normalized_room_name = runtime.room_name.casefold()
                if any(
                    registered.participation_mode is ParticipationMode.MULTIPLAYER
                    and registered.lifecycle is GameLifecycle.LOBBY
                    and registered.room_name is not None
                    and registered.room_name.casefold() == normalized_room_name
                    for registered in self._runtimes.values()
                ):
                    raise ValueError("Room name is already used by an active lobby.")
            normalized_room_code = normalize_room_code(room_code or runtime.room_code or "")
            if normalized_room_code:
                if runtime.participation_mode is not ParticipationMode.MULTIPLAYER:
                    raise ValueError("Only multiplayer runtimes may be registered with a room code.")
                if normalized_room_code in self._room_code_to_game_id:
                    raise ValueError(f"Room code already registered: {normalized_room_code}")
                runtime.room_code = normalized_room_code
            self._runtimes[runtime.game_id] = runtime
            if normalized_room_code:
                self._room_code_to_game_id[normalized_room_code] = runtime.game_id
            return runtime

    def create_runtime(self, *, host_display_name: str) -> tuple[GameRuntime, str]:
        runtime, raw_credential = GameRuntime.create(host_display_name=host_display_name)
        self.register(runtime)
        return runtime, raw_credential

    def create_multiplayer_runtime(
        self,
        *,
        host_display_name: str,
        room_name: str | None = None,
        advertised_origin: str | None = None,
    ) -> tuple[GameRuntime, str]:
        from app.runtime.game_runtime import create_multiplayer_runtime

        for _ in range(20):
            room_code = generate_room_code()
            if not self.room_code_available(room_code):
                continue
            runtime, raw_credential = create_multiplayer_runtime(
                host_display_name=host_display_name,
                room_code=room_code,
                room_name=room_name or f"Room {room_code}",
                advertised_origin=advertised_origin,
            )
            try:
                self.register(runtime, room_code=room_code)
            except ValueError as exc:
                if "Room code already registered" in str(exc):
                    continue
                raise
            return runtime, raw_credential
        raise ValueError("Could not allocate an unused room code.")

    def list_joinable_rooms(self) -> list[dict]:
        """Return safe discovery data for active Multiplayer lobbies."""

        with self._lock:
            runtimes = list(self._runtimes.values())

        rooms: list[dict] = []
        for runtime in runtimes:
            with runtime.lock:
                if (
                    runtime.participation_mode is not ParticipationMode.MULTIPLAYER
                    or runtime.lifecycle is not GameLifecycle.LOBBY
                    or not runtime.room_code
                ):
                    continue
                host = runtime.participants.get(runtime.host_participant_id)
                rooms.append(
                    {
                        "room_name": runtime.room_name or f"Room {runtime.room_code}",
                        "room_code": runtime.room_code,
                        "host_display_name": host.display_name if host else "Host",
                        "participant_count": len(runtime.participants),
                    }
                )
        return sorted(
            rooms,
            key=lambda room: (room["room_name"].casefold(), room["room_code"]),
        )

    def ensure_room_name_available(self, room_name: str) -> str:
        """Validate uniqueness among currently joinable lobbies."""

        cleaned_name = normalize_room_name(room_name)
        normalized_name = cleaned_name.casefold()
        with self._lock:
            conflict = any(
                runtime.participation_mode is ParticipationMode.MULTIPLAYER
                and runtime.lifecycle is GameLifecycle.LOBBY
                and runtime.room_name is not None
                and runtime.room_name.casefold() == normalized_name
                for runtime in self._runtimes.values()
            )
        if conflict:
            raise ValueError("Room name is already used by an active lobby.")
        return cleaned_name

    def get(self, game_id: str) -> GameRuntime:
        with self._lock:
            try:
                return self._runtimes[game_id]
            except KeyError as exc:
                raise KeyError(f"Runtime not found: {game_id}") from exc

    def exists(self, game_id: str) -> bool:
        with self._lock:
            return game_id in self._runtimes

    def room_code_available(self, room_code: str) -> bool:
        normalized_room_code = normalize_room_code(room_code)
        if not normalized_room_code:
            return False
        with self._lock:
            return normalized_room_code not in self._room_code_to_game_id

    def resolve_room_code(self, room_code: str) -> GameRuntime:
        normalized_room_code = normalize_room_code(room_code)
        with self._lock:
            game_id = self._room_code_to_game_id.get(normalized_room_code)
            runtime = self._runtimes.get(game_id) if game_id else None
        if runtime is None:
            raise KeyError(f"Room code not found: {normalized_room_code}")
        if (
            runtime.participation_mode is not ParticipationMode.MULTIPLAYER
            or runtime.lifecycle in {GameLifecycle.CLOSED, GameLifecycle.FAULTED}
        ):
            raise KeyError(f"Room code not active: {normalized_room_code}")
        return runtime

    def remove_room_code(self, room_code: str) -> None:
        normalized_room_code = normalize_room_code(room_code)
        if not normalized_room_code:
            return
        with self._lock:
            self._room_code_to_game_id.pop(normalized_room_code, None)

    def remove(self, game_id: str, *, close: bool = True) -> GameRuntime | None:
        with self._lock:
            runtime = self._runtimes.pop(game_id, None)
            if runtime is not None and runtime.room_code:
                self._room_code_to_game_id.pop(normalize_room_code(runtime.room_code), None)
        if runtime is not None and close:
            runtime.lifecycle = GameLifecycle.CLOSED
        return runtime

    def list_ids(self) -> list[str]:
        with self._lock:
            return sorted(self._runtimes)

    def list_summaries(self) -> list[RuntimeSummary]:
        with self._lock:
            runtimes = list(self._runtimes.values())
        return [
            RuntimeSummary(
                game_id=runtime.game_id,
                lifecycle=runtime.lifecycle,
                participant_count=len(runtime.participants),
                revision=runtime.revision,
                participation_mode=runtime.participation_mode,
                room_code=runtime.room_code,
            )
            for runtime in sorted(runtimes, key=lambda item: item.game_id)
        ]
