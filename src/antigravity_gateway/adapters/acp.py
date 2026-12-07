"""Adapter for the official `agy acp` Agent Client Protocol server.

`agy acp` is a subcommand of the official CLI that serves ACP (JSON-RPC 2.0
over stdio, protocol version 1) — the same interface Zed / JetBrains use.
This adapter implements the client side of the standard ACP lifecycle:

    initialize -> session/new -> session/prompt -> session/cancel / session/close

and translates `session/update` notifications into the gateway's
normalized event stream.

Status: implemented from the ACP specification and Google's ACP CLI
reference, but NOT live-verified (no `agy` binary on the build host).
See docs/verification.md.
"""

from __future__ import annotations

import asyncio
import json
import shutil
import threading
import time

from ..errors import AdapterUnavailableError
from .base import AdapterResult, AntigravityAdapter, EventSink, RunRequest


class AcpAdapter(AntigravityAdapter):
    kind = "acp"
    verified = False

    def __init__(self, binary: str = "agy"):
        self._binary = binary

    def health(self) -> dict:
        path = shutil.which(self._binary)
        return {
            "adapter": self.kind,
            "available": bool(path),
            "binary": path or self._binary,
            "protocol": "ACP (JSON-RPC 2.0 over stdio), `agy acp`",
            "verified_live_run": self.verified,
            "reason": None if path else f"'{self._binary}' not found on PATH",
        }

    def run(self, request: RunRequest, on_event: EventSink, cancel_event: threading.Event) -> AdapterResult:
        if not shutil.which(self._binary):
            raise AdapterUnavailableError(
                f"Antigravity CLI '{self._binary}' is not installed on the gateway host"
            )
        outcome: dict = {}

        def _runner() -> None:
            try:
                outcome["result"] = asyncio.run(self._run_async(request, on_event, cancel_event))
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        thread.join(timeout=request.timeout_seconds + 30)
        if "error" in outcome:
            raise AdapterUnavailableError(f"ACP session failed: {outcome['error']}")
        if "result" not in outcome:
            return AdapterResult(status="TIMEOUT", error="ACP session did not finish")
        return outcome["result"]

    async def _run_async(self, request: RunRequest, on_event: EventSink,
                         cancel_event: threading.Event) -> AdapterResult:
        started = time.time()
        proc = await asyncio.create_subprocess_exec(
            self._binary, "acp",
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE, cwd=request.cwd,
        )
        msg_id = 0
        pending: dict[int, asyncio.Future] = {}

        def _next_id() -> int:
            nonlocal msg_id
            msg_id += 1
            return msg_id

        async def _send(payload: dict) -> None:
            assert proc.stdin is not None
            proc.stdin.write((json.dumps(payload) + "\n").encode())
            await proc.stdin.drain()

        async def _call(method: str, params: dict) -> dict:
            rid = _next_id()
            fut: asyncio.Future = asyncio.get_running_loop().create_future()
            pending[rid] = fut
            await _send({"jsonrpc": "2.0", "id": rid, "method": method, "params": params})
            return await fut

        response_text: list[str] = []
        usage: dict = {}
        stop_reason: str | None = None

        async def _reader() -> None:
            nonlocal stop_reason
            assert proc.stdout is not None
            while True:
                line = await proc.stdout.readline()
                if not line:
                    break
                try:
                    msg = json.loads(line.decode())
                except json.JSONDecodeError:
                    continue
                if "id" in msg and ("result" in msg or "error" in msg):
                    fut = pending.pop(msg["id"], None)
                    if fut and not fut.done():
                        if "error" in msg:
                            fut.set_exception(RuntimeError(str(msg["error"])))
                        else:
                            fut.set_result(msg["result"])
                elif msg.get("method") == "session/update":
                    update = (msg.get("params") or {}).get("update") or {}
                    kind = update.get("sessionUpdate")
                    if kind == "agent_message_chunk":
                        text = ((update.get("content") or {}).get("text")) or ""
                        response_text.append(text)
                        on_event({"event": "step_update", "step_update": {
                            "state": "ACTIVE", "step_type": "agent_response", "text_delta": text}})
                    elif kind == "usage_update":
                        usage.update({k: v for k, v in update.items() if k != "sessionUpdate"})
                    on_event({"event": "acp_update", "update": update})

        reader_task = asyncio.create_task(_reader())
        session_id: str | None = None
        try:
            await _call("initialize", {
                "protocolVersion": 1,
                "clientCapabilities": {"fs": {"readTextFile": False, "writeTextFile": False},
                                       "terminal": False},
                "clientInfo": {"name": "antigravity-mcp-gateway", "version": "0.1.0"},
            })
            new_session = await _call("session/new", {"cwd": request.cwd, "mcpServers": []})
            session_id = new_session.get("sessionId")
            on_event({"event": "init", "conversation_id": session_id,
                      "init": {"cwd": request.cwd, "tools": [], "permission_mode": "acp"}})

            async def _cancel_watcher() -> None:
                while not cancel_event.is_set():
                    await asyncio.sleep(0.2)
                if session_id:
                    await _send({"jsonrpc": "2.0", "method": "session/cancel",
                                 "params": {"sessionId": session_id}})

            watcher = asyncio.create_task(_cancel_watcher())
            try:
                prompt_result = await asyncio.wait_for(
                    _call("session/prompt", {
                        "sessionId": session_id,
                        "prompt": [{"type": "text", "text": request.prompt}],
                    }),
                    timeout=request.timeout_seconds,
                )
                stop_reason = prompt_result.get("stopReason")
                if prompt_result.get("usage"):
                    usage.update(prompt_result["usage"])
            except asyncio.TimeoutError:
                if session_id:
                    await _send({"jsonrpc": "2.0", "method": "session/cancel",
                                 "params": {"sessionId": session_id}})
                return AdapterResult(status="TIMEOUT", error="ACP prompt timed out",
                                     conversation_id=session_id,
                                     duration_seconds=time.time() - started, usage=usage)
            finally:
                watcher.cancel()
            if session_id:
                await _send({"jsonrpc": "2.0", "method": "session/close",
                             "params": {"sessionId": session_id}})
        finally:
            reader_task.cancel()
            try:
                proc.terminate()
                await asyncio.wait_for(proc.wait(), timeout=5)
            except Exception:  # noqa: BLE001
                try:
                    proc.kill()
                except Exception:  # noqa: BLE001
                    pass

        if cancel_event.is_set() or stop_reason == "cancelled":
            return AdapterResult(status="CANCELLED", error="cancelled",
                                 conversation_id=session_id,
                                 duration_seconds=time.time() - started, usage=usage)
        result = {
            "conversation_id": session_id, "status": "SUCCESS",
            "response": "".join(response_text),
            "duration_seconds": time.time() - started, "num_turns": 1, "usage": usage,
        }
        on_event({"event": "result", "result": result})
        return AdapterResult(status="SUCCESS", response=result["response"],
                             conversation_id=session_id,
                             duration_seconds=result["duration_seconds"],
                             num_turns=1, usage=usage)
