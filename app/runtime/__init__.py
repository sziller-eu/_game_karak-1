"""Runtime ownership layer for Karak game instances.

This package is intentionally separate from ``app.engine.runtime``. It owns
game-session concepts such as participants, credentials, seat ownership, and
runtime registry entries, while ``DungeonGraph`` remains the game-rules engine.
"""

from app.runtime.game_runtime import (
    CredentialResolution,
    FaultInfo,
    GameLifecycle,
    GameRuntime,
    Participant,
    ParticipantCredentialRecord,
    ParticipationMode,
    SeatOwnership,
    create_multiplayer_runtime,
    create_hotseat_runtime,
    normalize_room_name,
)
from app.runtime.registry import (
    InMemoryGameRuntimeRegistry,
    RuntimeSummary,
    generate_room_code,
    normalize_room_code,
)
from app.runtime.session import (
    PARTICIPANT_TOKEN_HEADER,
    EXPECTED_REVISION_HEADER,
    RevisionConflict,
    RuntimeAccess,
    expected_revision_header,
    participant_token_header,
    require_host,
    resolve_runtime_access,
    run_runtime_mutation,
)
from app.runtime.gameplay_commands import (
    GameplayAuthority,
    active_runtime_seat_id,
    run_gameplay_command,
)

__all__ = [
    "CredentialResolution",
    "FaultInfo",
    "GameLifecycle",
    "GameRuntime",
    "InMemoryGameRuntimeRegistry",
    "Participant",
    "ParticipantCredentialRecord",
    "PARTICIPANT_TOKEN_HEADER",
    "EXPECTED_REVISION_HEADER",
    "ParticipationMode",
    "RevisionConflict",
    "RuntimeSummary",
    "RuntimeAccess",
    "SeatOwnership",
    "create_multiplayer_runtime",
    "create_hotseat_runtime",
    "generate_room_code",
    "normalize_room_code",
    "normalize_room_name",
    "expected_revision_header",
    "participant_token_header",
    "require_host",
    "resolve_runtime_access",
    "run_runtime_mutation",
    "GameplayAuthority",
    "active_runtime_seat_id",
    "run_gameplay_command",
]
