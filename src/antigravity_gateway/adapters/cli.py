"""Adapter for the official Antigravity CLI (`agy`) in headless mode.

Verified against Google's official documentation
("Headless mode - Antigravity CLI", antigravity.google/docs):

    agy -p "<prompt>" --output-format stream-json

- stdout is NDJSON: one `init` event, `step_update` events, one `result`.
- The `result` payload mirrors the `--output-format json` envelope:
  conversation_id / status / response / error / duration_seconds /
  num_turns / usage{input_tokens, output_tokens, thinking_tokens,
  cache_read_tokens, total_tokens}.
- Sessions resume with `--conversation <id>` (or `--continue`).
- Diagnostics go to stderr; stdout stays machine-readable.

The gateway never passes `--dangerously-skip-permissions`: the CLI's
default `request-review` permission mode stays in force inside the
official runtime. Authentication is the CLI's own cached login (or a
GEMINI_API_KEY the operator configured for the CLI) — the gateway never
reads, stores or forwards Antigravity credentials.

Status of this adapter: implemented from the official spec; it is only
marked `verified` after a live run against a real `agy` binary (see
docs/verification.md). Where no `agy` exists, health() reports that
honestly and run() raises AdapterUnavailableError.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

from ..errors import AdapterUnavailableError
from .base import AdapterResult, AntigravityAdapter, EventSink, RunRequest


# Read-only shell commands allowed in plan runs. Headless agy cannot prompt, so without these allow-rules its
# first `ls`/`cat` is auto-denied and the run ends SUCCESS with an EMPTY response (observed with agy 1.5.25).
# --settings is session-only ("never saved"). Plan mode still blocks workspace-modifying commands.
READ_ONLY_ALLOW = ["command(ls)", "command(cat)", "command(git status)", "command(git log)", "command(git diff)"]
_UUID = re.compile(r"^[0-9a-fA-F-]{36}$")


def plan_artifact(conversation_id: str | None, home: str | None, limit: int = 100_000) -> str | None:
    """agy plan mode writes its plan to <home>/.gemini/antigravity-cli/brain/<conversation>/implementation_plan.md
    and only links it in the reply. Read that single file (conversation id validated as a UUID)."""
    if not conversation_id or not home or not _UUID.match(conversation_id):
        return None
    f = Path(home) / ".gemini" / "antigravity-cli" / "brain" / conversation_id / "implementation_plan.md"
    try:
        return f.read_text(errors="replace")[:limit] if f.is_file() else None
    except OSError:
        return None


class AgyCliAdapter(AntigravityAdapter):
    kind = "cli"
    verified = False  # flipped only by an actual live verification run

    def __init__(self, binary: str = "agy"):
        self._binary = binary

    # -- health ---------------------------------------------------------
    def health(self) -> dict:
        path = shutil.which(self._binary)
        if not path:
            return {
                "adapter": self.kind,
                "available": False,
                "binary": self._binary,
                "reason": f"'{self._binary}' not found on PATH. Install the official "
                          "Antigravity CLI and authenticate it once interactively.",
            }
        version = None
        try:
            proc = subprocess.run(
                [self._binary, "--version"], capture_output=True, text=True, timeout=15
            )
            version = (proc.stdout or proc.stderr).strip().splitlines()[0] if (proc.stdout or proc.stderr) else None
        except Exception as exc:  # noqa: BLE001 - health must never raise
            return {"adapter": self.kind, "available": False, "binary": path, "reason": str(exc)}
        return {
            "adapter": self.kind,
            "available": True,
            "binary": path,
            "version": version,
            "verified_live_run": self.verified,
        }

    # -- execution ------------------------------------------------------
    def build_argv(self, request: RunRequest) -> list[str]:
        """Fixed argv construction. The prompt is a single argv element;
        no shell is involved anywhere in this adapter."""
        # Never start the prompt with "/": agy would expand it as a slash command.
        # Do NOT pass --disable-slash-commands: in agy 1.5.25 it turns `--mode plan` into a no-op.
        prompt = request.prompt
        if prompt.lstrip().startswith("/"):
            prompt = "[Antigravity MCP Gateway task]\n" + prompt
        argv = [self._binary, "-p", prompt, "--output-format", "stream-json",
                "--mode", "plan" if request.plan_only else "accept-edits", "--sandbox"]
        if request.plan_only:
            argv += ["--settings", json.dumps({"permissions": {"allow": READ_ONLY_ALLOW}})]
        if request.model:
            argv += ["--model", request.model]
        if request.conversation_id:
            argv += ["--conversation", request.conversation_id]
        return argv

    def run(self, request: RunRequest, on_event: EventSink, cancel_event: threading.Event) -> AdapterResult:
        if not shutil.which(self._binary):
            raise AdapterUnavailableError(
                f"Antigravity CLI '{self._binary}' is not installed on the gateway host"
            )
        started = time.time()
        proc = subprocess.Popen(
            self.build_argv(request),
            cwd=request.cwd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            bufsize=1,
        )

        def _drain_stderr() -> None:
            assert proc.stderr is not None
            for line in proc.stderr:
                on_event({"event": "stderr", "text": line.rstrip("\n")})

        stderr_thread = threading.Thread(target=_drain_stderr, daemon=True)
        stderr_thread.start()

        result_payload: dict | None = None
        timed_out = False
        try:
            assert proc.stdout is not None
            for line in proc.stdout:
                if cancel_event.is_set():
                    proc.terminate()
                    break
                if time.time() - started > request.timeout_seconds:
                    timed_out = True
                    proc.terminate()
                    break
                line = line.strip()
                if not line:
                    continue
                try:
                    event = json.loads(line)
                except json.JSONDecodeError:
                    on_event({"event": "stderr", "text": f"unparsable stdout line: {line[:200]}"})
                    continue
                on_event(event)
                if event.get("event") == "result":
                    result_payload = event.get("result") or {}
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=10)
        finally:
            stderr_thread.join(timeout=2)

        duration = time.time() - started
        if cancel_event.is_set():
            return AdapterResult(status="CANCELLED", error="cancelled by request",
                                 duration_seconds=duration)
        if timed_out:
            return AdapterResult(status="TIMEOUT", error=f"exceeded {request.timeout_seconds}s",
                                 duration_seconds=duration)
        if result_payload is None:
            return AdapterResult(
                status="ERROR",
                error=f"agy exited with code {proc.returncode} without a result event",
                duration_seconds=duration,
            )
        response = str(result_payload.get("response", ""))
        if request.plan_only:
            art = plan_artifact(result_payload.get("conversation_id"), os.environ.get("HOME"))
            if art:
                response = (response + "\n\n--- implementation_plan.md (written by agy in plan mode) ---\n" + art).strip()
        return AdapterResult(
            status=str(result_payload.get("status", "ERROR")),
            response=response,
            error=result_payload.get("error"),
            conversation_id=result_payload.get("conversation_id"),
            duration_seconds=float(result_payload.get("duration_seconds", duration)),
            num_turns=int(result_payload.get("num_turns", 0)),
            usage=dict(result_payload.get("usage", {})),
        )
