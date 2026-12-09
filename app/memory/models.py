"""Data structures shared by the memory backends.

The checkpointer owns short-lived conversation state.  Qdrant stores durable
records, which are classified so retrieval can distinguish preferences from
individual image-generation events.
"""

from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal

MemoryType = Literal["working", "episodic", "semantic", "perceptual"]

_LEGACY_KIND_TO_MEMORY_TYPE: dict[str, MemoryType] = {
    "conversation": "working",
    "image_task": "episodic",
    "preference": "semantic",
    "visual": "perceptual",
    "visual_observation": "perceptual",
}

_MEMORY_TYPE_TO_LEGACY_KIND: dict[MemoryType, str] = {
    "working": "conversation",
    "episodic": "image_task",
    "semantic": "preference",
    "perceptual": "visual_observation",
}


def normalize_memory_type(value: str | None, kind: str | None = None) -> MemoryType:
    """Normalize new and legacy records to one of the four memory types."""

    if value in {"working", "episodic", "semantic", "perceptual"}:
        return value
    if kind in _LEGACY_KIND_TO_MEMORY_TYPE:
        return _LEGACY_KIND_TO_MEMORY_TYPE[kind]
    return "episodic"


@dataclass(slots=True)
class MemoryItem:
    """A durable memory record and its Qdrant payload metadata.

    ``kind`` remains as a compatibility alias for existing callers and old
    payloads. New code should use ``memory_type`` and ``importance``.
    """

    text: str
    kind: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)
    created_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    memory_type: MemoryType | None = None
    importance: float = 0.5
    id: str | None = None
    session_id: str | None = None
    request_id: str | None = None
    user_id: str | None = None
    enabled: bool = True
    relevance_score: float | None = None

    def __post_init__(self) -> None:
        self.memory_type = normalize_memory_type(self.memory_type, self.kind)
        self.importance = float(self.importance)
        if not 0.0 <= self.importance <= 1.0:
            raise ValueError("Memory importance must be between 0.0 and 1.0")
        if self.kind is None:
            self.kind = _MEMORY_TYPE_TO_LEGACY_KIND[self.memory_type]

