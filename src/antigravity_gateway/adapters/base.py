"""Adapter interface shared by CLI / ACP / SDK / Mock implementations."""

from __future__ import annotations

import threading
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Callable


@dataclass
class RunRequest:
    prompt: str
    cwd: str
    timeout_seconds: int = 900
    model: str | None = None
    conversation_id: str | None = None
    plan_only: bool = False


@dataclass
class AdapterResult:
    status: str  # SUCCESS | ERROR | CANCELLED | TIMEOUT
    response: str = ""
    error: str | None = None
    conversation_id: str | None = None
    duration_seconds: float = 0.0
    num_turns: int = 0
    usage: dict = field(default_factory=dict)


# An event sink receives normalized stream events:
# {"event": "init"|"step_update"|"result"|"stderr", ...payload}
EventSink = Callable[[dict], None]


class AntigravityAdapter(ABC):
    kind: str = "base"
    verified: bool = False  # True only if exercised against the real runtime

    @abstractmethod
    def health(self) -> dict:
        """Return adapter-specific health facts (never raises)."""

    @abstractmethod
    def run(
        self,
        request: RunRequest,
        on_event: EventSink,
        cancel_event: threading.Event,
    ) -> AdapterResult:
        """Execute one task synchronously, streaming events to on_event.

        Implementations must honor cancel_event and request.timeout_seconds.
        """
