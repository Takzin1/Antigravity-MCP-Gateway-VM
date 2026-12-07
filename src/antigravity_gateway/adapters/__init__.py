"""Execution adapters.

The gateway talks to Google Antigravity exclusively through adapters:

- ``cli``  — official `agy` CLI in headless mode (primary, documented).
- ``acp``  — official `agy acp` Agent Client Protocol server (JSON-RPC/stdio).
- ``sdk``  — official `google-antigravity` Python SDK (optional dependency).
- ``mock`` — deterministic stub for development and tests. It never touches
  a real model and is always labelled as a mock in health output.

Adapters never see Antigravity credentials: `agy` uses its own cached
login / GEMINI_API_KEY inside the official runtime, exactly as Google's
documentation prescribes. Extracting or forwarding Antigravity OAuth
tokens is prohibited by design (and by Google's Antigravity Terms §6).
"""

from __future__ import annotations

import shutil

from ..config import GatewayConfig
from ..errors import AdapterUnavailableError
from .base import AntigravityAdapter


def build_adapter(config: GatewayConfig) -> AntigravityAdapter:
    kind = config.adapter
    if kind == "auto":
        kind = "cli" if shutil.which(config.agy_binary) else "mock"
    if kind == "cli":
        from .cli import AgyCliAdapter

        return AgyCliAdapter(binary=config.agy_binary)
    if kind == "acp":
        from .acp import AcpAdapter

        return AcpAdapter(binary=config.agy_binary)
    if kind == "sdk":
        from .sdk import SdkAdapter

        return SdkAdapter()
    if kind == "mock":
        from .mock import MockAdapter

        return MockAdapter()
    raise AdapterUnavailableError(f"Unknown adapter kind: {kind}")


__all__ = ["AntigravityAdapter", "build_adapter"]
