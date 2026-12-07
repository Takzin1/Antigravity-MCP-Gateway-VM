"""Deterministic mock adapter — DEVELOPMENT / TEST STUB.

This adapter NEVER talks to Google Antigravity or any model. It exists so
the gateway's task lifecycle, worktree isolation, diff and test plumbing
can be developed and tested on hosts without `agy`. It is always labelled
"mock" in health output, and production deployments must use cli/acp/sdk.

Behavior: emits the same normalized event shape as the CLI adapter
(init -> step_update -> result), optionally writes a marker file into the
working directory to simulate a change, honors cancellation and timeout.
"""

from __future__ import annotations

import os
import threading
import time

from .base import AdapterResult, AntigravityAdapter, EventSink, RunRequest


class MockAdapter(AntigravityAdapter):
    kind = "mock"
    verified = False

    def __init__(self, step_delay: float = 0.05):
        self._step_delay = step_delay

    def health(self) -> dict:
        return {
            "adapter": "mock",
            "available": True,
            "stub": True,
            "reason": "Mock adapter: no real Antigravity runtime is contacted. "
                      "Install `agy` and select adapter=cli/acp for real execution.",
        }

    def run(self, request: RunRequest, on_event: EventSink, cancel_event: threading.Event) -> AdapterResult:
        started = time.time()
        conversation_id = request.conversation_id or "mock-conversation-0001"
        on_event({"event": "init", "conversation_id": conversation_id,
                  "init": {"cwd": request.cwd, "tools": [], "permission_mode": "mock"}})
        steps = 3 if not request.plan_only else 1
        for i in range(steps):
            if cancel_event.is_set():
                return AdapterResult(status="CANCELLED", error="cancelled by request",
                                     conversation_id=conversation_id,
                                     duration_seconds=time.time() - started)
            if time.time() - started > request.timeout_seconds:
                return AdapterResult(status="TIMEOUT", error="mock timeout",
                                     conversation_id=conversation_id,
                                     duration_seconds=time.time() - started)
            time.sleep(self._step_delay)
            on_event({"event": "step_update", "step_update": {
                "conversation_id": conversation_id, "step_index": i, "state": "DONE",
                "step_type": "agent_response",
                "text_delta": f"[mock] step {i + 1} for task in {os.path.basename(request.cwd)}\n",
            }})
        if not request.plan_only and os.environ.get("AGW_MOCK_WRITE_FILE", "1") == "1":
            marker = os.path.join(request.cwd, "AGW_MOCK_CHANGE.md")
            with open(marker, "a", encoding="utf-8") as fh:
                fh.write(f"\n<!-- mock change at {time.strftime('%Y-%m-%dT%H:%M:%S')} -->\n")
        response = "[mock] plan completed (no changes made)" if request.plan_only else \
            "[mock] task executed by MockAdapter; no real Antigravity run took place."
        result = {
            "conversation_id": conversation_id, "status": "SUCCESS", "response": response,
            "duration_seconds": time.time() - started, "num_turns": 1,
            "usage": {"input_tokens": 0, "output_tokens": 0, "thinking_tokens": 0,
                      "cache_read_tokens": 0, "total_tokens": 0},
        }
        on_event({"event": "result", "result": result})
        return AdapterResult(
            status="SUCCESS", response=response, conversation_id=conversation_id,
            duration_seconds=result["duration_seconds"], num_turns=1, usage=result["usage"],
        )
