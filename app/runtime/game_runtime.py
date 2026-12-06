from __future__ import annotations

import hashlib
import hmac
import re
import secrets
import threading
import uuid
from dataclasses import dataclass, field
from enum import Enum
from typing import Iterable

from app.engine.game_engine import DungeonGraph
from app.services.lobby import LobbyService


class GameLifecycle(str, Enum):
    """Runtime-level lifecycle for one game instance."""

    LOBBY = "lobby"
    IN_GAME = "in_game"
    RESULTS = "results"
    FAULTED = "faulted"
    CLOSED = "closed"


class ParticipationMode(str, Enum):
    """Runtime-level participation policy, independent from DungeonGraph."""

    HOTSEAT = "hotseat"
    MULTIPLAYER = "multiplayer"


def _new_opaque_id() -> str:
    return uuid.uuid4().hex


def normalize_display_name(display_name: str, *, max_length: int = 64) -> str:
    """Normalize and validate participant display names."""

    cleaned_name = str(display_name or "").strip()
    if not cleaned_name:
        raise ValueError("Display name must be non-empty.")
    if len(cleaned_name) > max_length:
        raise ValueError(f"Display name cannot exceed {max_length} characters.")
    return cleaned_name


def normalize_room_name(room_name: str, *, max_length: int = 40) -> str:
    """Normalize a human-facing Multiplayer room name."""

    cleaned_name = " ".join(str(room_name or "").split())
    if len(cleaned_name) < 3:
        raise ValueError("Room name must contain at least 3 characters.")
    if len(cleaned_name) > max_length:
        raise ValueError(f"Room name cannot exceed {max_length} characters.")
    return cleaned_name


def _credential_digest(raw_credential: str) -> str:
    return hashlib.sha256(raw_credential.encode("utf-8")).hexdigest()


def _sanitize_fault_message(message: str) -> str:
    # Token-like values from secrets.token_urlsafe(32) are 43 chars. Redact
    # long URL-safe runs so fault diagnostics cannot retain raw credentials.
    return re.sub(r"[A-Za-z0-9_-]{32,}", "[redacted]", str(message))


def generate_participant_credential() -> str:
    """Generate an opaque participant credential with at least 256 bits."""

    return secrets.token_urlsafe(32)


@dataclass
class Participant:
    """One game-scoped membership, separate from player seats and app auth."""

    participant_id: str
    display_name: str
    is_host: bool = False
    owned_player_ids: set[str] = field(default_factory=set)

    @classmethod
    def create(cls, *, display_name: str, is_host: bool = False) -> "Participant":
        cleaned_name = normalize_display_name(display_name)
        return cls(
            participant_id=_new_opaque_id(),
            display_name=cleaned_name,
            is_host=is_host,
        )

    def to_safe_dict(self) -> dict:
        return {
            "participant_id": self.participant_id,
            "display_name": self.display_name,
            "is_host": self.is_host,
            "owned_player_ids": sorted(self.owned_player_ids),
        }


@dataclass(frozen=True)
class ParticipantCredentialRecord:
    """Server-side credential index entry.

    The raw credential is returned once by creation helpers and is never stored
    in this record.
    """

    participant_id: str
    credential_digest: str

    @classmethod
    def create(cls, *, participant_id: str) -> tuple["ParticipantCredentialRecord", str]:
        raw_credential = generate_participant_credential()
        return (
            cls(
                participant_id=participant_id,
                credential_digest=_credential_digest(raw_credential),
            ),
            raw_credential,
        )

    def matches(self, raw_credential: str) -> bool:
        supplied_digest = _credential_digest(raw_credential)
        return hmac.compare_digest(self.credential_digest, supplied_digest)


@dataclass(frozen=True)
class CredentialResolution:
    """Result of resolving an opaque participant credential."""

    participant_id: str
    participant: Participant


@dataclass
class SeatOwnership:
    """Owns the player-seat to participant mapping for one runtime."""

    _seat_to_participant: dict[str, str] = field(default_factory=dict)

    def assign_seat(
        self,
        *,
        player_id: str,
        participant_id: str,
        known_participant_ids: set[str],
        allow_reassign: bool = False,
    ) -> None:
        if participant_id not in known_participant_ids:
            raise ValueError("Cannot assign seat to unknown participant.")
        cleaned_player_id = str(player_id).strip()
        if not cleaned_player_id:
            raise ValueError("player_id must be non-empty.")
        if cleaned_player_id in self._seat_to_participant and not allow_reassign:
            raise ValueError("Seat is already assigned.")
        self._seat_to_participant[cleaned_player_id] = participant_id

    def reassign_seat(
        self,
        *,
        player_id: str,
        participant_id: str,
        known_participant_ids: set[str],
    ) -> None:
        self.assign_seat(
            player_id=player_id,
            participant_id=participant_id,
            known_participant_ids=known_participant_ids,
            allow_reassign=True,
        )

    def unassign_seat(self, player_id: str) -> None:
        self._seat_to_participant.pop(str(player_id), None)

    def owner_of(self, player_id: str) -> str | None:
        return self._seat_to_participant.get(str(player_id))

    def seats_owned_by(self, participant_id: str) -> list[str]:
        return sorted(
            player_id
            for player_id, owner_id in self._seat_to_participant.items()
            if owner_id == participant_id
        )

    def participant_owns_seat(self, *, participant_id: str, player_id: str) -> bool:
        return self.owner_of(player_id) == participant_id

    def to_safe_dict(self) -> dict[str, str]:
        return dict(sorted(self._seat_to_participant.items()))


@dataclass(frozen=True)
class FaultInfo:
    """Sanitized runtime fault details suitable for diagnostics."""

    category: str
    message: str
    revision: int

    def to_safe_dict(self) -> dict:
        return {
            "category": self.category,
            "message": self.message,
            "revision": self.revision,
        }


@dataclass
class GameRuntime:
    """Process-local owner for one authoritative Karak game runtime."""

    game_id: str
    graph: DungeonGraph
    lifecycle: GameLifecycle
    host_participant_id: str
    participation_mode: ParticipationMode = ParticipationMode.HOTSEAT
    room_code: str | None = None
    room_name: str | None = None
    advertised_origin: str | None = None
    participants: dict[str, Participant] = field(default_factory=dict)
    _credential_records: dict[str, ParticipantCredentialRecord] = field(default_factory=dict)
    seat_ownership: SeatOwnership = field(default_factory=SeatOwnership)
    lobby: LobbyService = field(default_factory=LobbyService)
    revision: int = 0
    lock: threading.Lock = field(default_factory=threading.Lock)
    fault_info: FaultInfo | None = None

    def __post_init__(self) -> None:
        self._validate_invariants()

    @classmethod
    def create(
        cls,
        *,
        host_display_name: str,
        participation_mode: ParticipationMode = ParticipationMode.HOTSEAT,
        graph: DungeonGraph | None = None,
        game_id: str | None = None,
        room_code: str | None = None,
        room_name: str | None = None,
        advertised_origin: str | None = None,
    ) -> tuple["GameRuntime", str]:
        host = Participant.create(display_name=host_display_name, is_host=True)
        credential_record, raw_credential = ParticipantCredentialRecord.create(
            participant_id=host.participant_id,
        )
        runtime = cls(
            game_id=game_id or _new_opaque_id(),
            graph=graph or DungeonGraph(),
            lifecycle=GameLifecycle.LOBBY,
            host_participant_id=host.participant_id,
            participation_mode=participation_mode,
            room_code=room_code,
            room_name=normalize_room_name(room_name) if room_name is not None else None,
            advertised_origin=advertised_origin,
            participants={host.participant_id: host},
            _credential_records={credential_record.credential_digest: credential_record},
        )
        return runtime, raw_credential

    def add_participant(
        self,
        *,
        display_name: str,
        is_host: bool = False,
    ) -> tuple[Participant, str]:
        if is_host:
            raise ValueError("Runtime already has a host participant.")
        self._ensure_unique_display_name(display_name)
        participant = Participant.create(display_name=display_name, is_host=False)
        credential_record, raw_credential = ParticipantCredentialRecord.create(
            participant_id=participant.participant_id,
        )
        self.participants[participant.participant_id] = participant
        self._credential_records[credential_record.credential_digest] = credential_record
        self._validate_invariants()
        return participant, raw_credential

    def revoke_participant_credential(self, participant_id: str) -> bool:
        """Remove all credential records for one participant."""

        removed = False
        for digest, record in list(self._credential_records.items()):
            if record.participant_id == participant_id:
                del self._credential_records[digest]
                removed = True
        return removed

    def revoke_all_participant_credentials(self) -> None:
        """Remove every participant credential for this runtime."""

        self._credential_records.clear()

    def participant_exists(self, participant_id: str) -> bool:
        return participant_id in self.participants

    def remove_participant(self, participant_id: str, *, revoke_credentials: bool = True) -> Participant:
        """Remove a non-host participant and any owned seats from this runtime."""

        if participant_id == self.host_participant_id:
            raise ValueError("Host participant cannot be removed with remove_participant.")
        try:
            participant = self.participants.pop(participant_id)
        except KeyError as exc:
            raise ValueError("Participant does not belong to this runtime.") from exc

        for player_id in self.seat_ownership.seats_owned_by(participant_id):
            self.seat_ownership.unassign_seat(player_id)
        if revoke_credentials:
            self.revoke_participant_credential(participant_id)
        self._sync_participant_owned_seats()
        self._validate_invariants()
        return participant

    def assign_seat(
        self,
        *,
        player_id: str,
        participant_id: str,
        allow_reassign: bool = False,
    ) -> None:
        self.seat_ownership.assign_seat(
            player_id=player_id,
            participant_id=participant_id,
            known_participant_ids=set(self.participants),
            allow_reassign=allow_reassign,
        )
        self._sync_participant_owned_seats()
        self._validate_invariants()

    def reassign_seat(self, *, player_id: str, participant_id: str) -> None:
        self.assign_seat(
            player_id=player_id,
            participant_id=participant_id,
            allow_reassign=True,
        )

    def unassign_seat(self, player_id: str) -> None:
        self.seat_ownership.unassign_seat(player_id)
        self._sync_participant_owned_seats()
        self._validate_invariants()

    def resolve_credential(self, raw_credential: str) -> CredentialResolution | None:
        supplied_digest = _credential_digest(raw_credential)
        for stored_digest, record in self._credential_records.items():
            if hmac.compare_digest(stored_digest, supplied_digest) and record.matches(raw_credential):
                participant = self.participants.get(record.participant_id)
                if participant is None:
                    return None
                return CredentialResolution(
                    participant_id=record.participant_id,
                    participant=participant,
                )
        return None

    def increment_revision(self) -> int:
        self.revision += 1
        self._validate_invariants()
        return self.revision

    def mark_faulted(self, *, category: str, message: str) -> FaultInfo:
        self.lifecycle = GameLifecycle.FAULTED
        self.fault_info = FaultInfo(
            category=_sanitize_fault_message(category).strip() or "runtime_fault",
            message=_sanitize_fault_message(message).strip() or "Runtime fault.",
            revision=self.revision,
        )
        self._validate_invariants()
        return self.fault_info

    def to_safe_summary(self) -> dict:
        return {
            "game_id": self.game_id,
            "lifecycle": self.lifecycle.value,
            "participation_mode": self.participation_mode.value,
            "room_code": self.room_code,
            "room_name": self.room_name,
            "advertised_origin": self.advertised_origin,
            "host_participant_id": self.host_participant_id,
            "participant_count": len(self.participants),
            "revision": self.revision,
            "fault_info": self.fault_info.to_safe_dict() if self.fault_info else None,
        }

    def to_safe_state(self) -> dict:
        return {
            **self.to_safe_summary(),
            "participants": {
                participant_id: participant.to_safe_dict()
                for participant_id, participant in sorted(self.participants.items())
            },
            "seat_ownership": self.seat_ownership.to_safe_dict(),
        }

    def _sync_participant_owned_seats(self) -> None:
        for participant in self.participants.values():
            participant.owned_player_ids = set(
                self.seat_ownership.seats_owned_by(participant.participant_id)
            )

    def _validate_invariants(self) -> None:
        if self.revision < 0:
            raise ValueError("Runtime revision cannot be negative.")
        if self.host_participant_id not in self.participants:
            raise ValueError("Host participant must belong to the runtime.")
        host_count = sum(1 for p in self.participants.values() if p.is_host)
        if host_count != 1:
            raise ValueError("Runtime must have exactly one host participant.")
        if not self.participants[self.host_participant_id].is_host:
            raise ValueError("host_participant_id must identify the host participant.")
        known_participant_ids = set(self.participants)
        for owner_id in self.seat_ownership.to_safe_dict().values():
            if owner_id not in known_participant_ids:
                raise ValueError("Seat owner must belong to the runtime.")

    def _ensure_unique_display_name(self, display_name: str) -> None:
        cleaned_name = normalize_display_name(display_name)
        normalized = cleaned_name.casefold()
        if any(participant.display_name.casefold() == normalized for participant in self.participants.values()):
            raise ValueError("Display name is already used in this game.")


def create_hotseat_runtime(
    *,
    host_display_name: str,
    player_ids: Iterable[str],
    graph: DungeonGraph | None = None,
) -> tuple[GameRuntime, str]:
    """Create one runtime where one host participant owns all supplied seats."""

    runtime, raw_credential = GameRuntime.create(
        host_display_name=host_display_name,
        participation_mode=ParticipationMode.HOTSEAT,
        graph=graph,
    )
    for player_id in player_ids:
        runtime.assign_seat(
            player_id=str(player_id),
            participant_id=runtime.host_participant_id,
        )
    return runtime, raw_credential


def create_multiplayer_runtime(
    *,
    host_display_name: str,
    room_code: str,
    room_name: str | None = None,
    advertised_origin: str | None = None,
    graph: DungeonGraph | None = None,
) -> tuple[GameRuntime, str]:
    """Create one joinable lobby runtime with one host participant."""

    return GameRuntime.create(
        host_display_name=host_display_name,
        participation_mode=ParticipationMode.MULTIPLAYER,
        graph=graph,
        room_code=room_code,
        room_name=room_name,
        advertised_origin=advertised_origin,
    )
