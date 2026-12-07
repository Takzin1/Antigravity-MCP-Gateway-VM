"""Adapter for the official Google Antigravity Python SDK.

The SDK is published on PyPI as `google-antigravity` (pre-1.0 / Alpha;
GitHub: google-antigravity/antigravity-sdk-python). Its high-level API is:

    from google.antigravity import Agent, LocalAgentConfig
    async with Agent(LocalAgentConfig()) as agent:
        response = await agent.chat("...")
        text = await response.text()

Authentication is the SDK's own: GEMINI_API_KEY, or Vertex AI /
Gemini Enterprise Agent Platform settings in LocalAgentConfig. The SDK
has no Google-account OAuth flow (that belongs to the app/CLI), so this
adapter never handles Antigravity sign-in tokens.

Status: implemented against the documented API surface, but NOT
live-verified — the SDK is an optional dependency and is not installed
on the build host. Install with: pip install "antigravity-mcp-gateway[sdk]"
"""

from __future__ import annotations

import asyncio
import threading
import time

from ..errors import AdapterUnavailableError
from .base import AdapterResult, AntigravityAdapter, EventSink, RunRequest


class SdkAdapter(AntigravityAdapter):
    kind = "sdk"
    verified = False

    def _import_sdk(self):
        try:
            import google.antigravity as sdk
        except ImportError as exc:
            raise AdapterUnavailableError(
                "google-antigravity SDK is not installed. "
                "Install the optional extra: pip install 'antigravity-mcp-gateway[sdk]'"
            ) from exc
        return sdk

    def health(self) -> dict:
        try:
            sdk = self._import_sdk()
        except AdapterUnavailableError as exc:
            return {"adapter": self.kind, "available": False, "reason": exc.message,
                    "verified_live_run": False}
        return {
            "adapter": self.kind,
            "available": True,
            "sdk_version": getattr(sdk, "__version__", "unknown"),
            "verified_live_run": self.verified,
            "note": "Pre-1.0 SDK (Alpha). Pin the version in production.",
        }

    def run(self, request: RunRequest, on_event: EventSink, cancel_event: threading.Event) -> AdapterResult:
        sdk = self._import_sdk()
        outcome: dict = {}

        def _runner() -> None:
            try:
                outcome["result"] = asyncio.run(self._run_async(sdk, request, on_event, cancel_event))
            except Exception as exc:  # noqa: BLE001
                outcome["error"] = exc

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        thread.join(timeout=request.timeout_seconds + 30)
        if "error" in outcome:
            raise AdapterUnavailableError(f"SDK run failed: {outcome['error']}")
        if "result" not in outcome:
            return AdapterResult(status="TIMEOUT", error="SDK run did not finish")
        return outcome["result"]

    async def _run_async(self, sdk, request: RunRequest, on_event: EventSink,
                         cancel_event: threading.Event) -> AdapterResult:
        started = time.time()
        on_event({"event": "init", "init": {"cwd": request.cwd, "tools": [],
                                            "permission_mode": "sdk-default"}})
        config = sdk.LocalAgentConfig()
        async with sdk.Agent(config) as agent:
            async def _chat():
                response = await agent.chat(request.prompt)
                return await response.text()

            chat_task = asyncio.create_task(_chat())
            while not chat_task.done():
                if cancel_event.is_set():
                    chat_task.cancel()
                    return AdapterResult(status="CANCELLED", error="cancelled by request",
                                         duration_seconds=time.time() - started)
                if time.time() - started > request.timeout_seconds:
                    chat_task.cancel()
                    return AdapterResult(status="TIMEOUT", error="SDK run timed out",
                                         duration_seconds=time.time() - started)
                await asyncio.sleep(0.2)
            text = chat_task.result()
        on_event({"event": "step_update", "step_update": {
            "state": "DONE", "step_type": "agent_response", "text_delta": text}})
        result = {"status": "SUCCESS", "response": text,
                  "duration_seconds": time.time() - started, "num_turns": 1, "usage": {}}
        on_event({"event": "result", "result": result})
        return AdapterResult(status="SUCCESS", response=text,
                             duration_seconds=result["duration_seconds"], num_turns=1)
