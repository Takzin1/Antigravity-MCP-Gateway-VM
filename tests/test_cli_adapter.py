"""CLI adapter tests use a fake `agy` executable (a test double) that emits
the documented stream-json NDJSON. This verifies the adapter's argv
construction and stream parsing without a real Antigravity installation.
It does NOT verify behavior of the real `agy` binary.
"""

import json
import stat
import threading
from pathlib import Path

import pytest

from antigravity_gateway.adapters.base import RunRequest
from antigravity_gateway.adapters.cli import AgyCliAdapter

FAKE_AGY = """#!/usr/bin/env python3
import json, sys
events = [
    {"event": "init", "conversation_id": "conv-123",
     "init": {"cwd": "/tmp", "tools": ["run_command"], "permission_mode": "request-review"}},
    {"event": "step_update", "step_update": {"conversation_id": "conv-123", "step_index": 0,
     "state": "DONE", "step_type": "agent_response", "text_delta": "hello"}},
    {"event": "result", "result": {"conversation_id": "conv-123", "status": "SUCCESS",
     "response": "hello world", "duration_seconds": 1.5, "num_turns": 1,
     "usage": {"input_tokens": 10, "output_tokens": 2, "thinking_tokens": 1,
               "cache_read_tokens": 3, "total_tokens": 12}}},
]
for e in events:
    print(json.dumps(e), flush=True)
"""


@pytest.fixture()
def fake_agy(tmp_path, monkeypatch):
    bindir = tmp_path / "bin"
    bindir.mkdir()
    script = bindir / "agy"
    script.write_text(FAKE_AGY, encoding="utf-8")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setenv("PATH", f"{bindir}:{__import__('os').environ['PATH']}")
    return bindir


def test_cli_adapter_parses_stream_json(fake_agy, tmp_path):
    adapter = AgyCliAdapter(binary="agy")
    health = adapter.health()
    assert health["available"] is True
    events: list[dict] = []
    result = adapter.run(
        RunRequest(prompt="say hello", cwd=str(tmp_path), timeout_seconds=30),
        events.append,
        threading.Event(),
    )
    assert result.status == "SUCCESS"
    assert result.response == "hello world"
    assert result.conversation_id == "conv-123"
    assert result.usage["total_tokens"] == 12
    assert [e["event"] for e in events] == ["init", "step_update", "result"]


def test_cli_adapter_argv_is_fixed_and_shell_free(fake_agy):
    adapter = AgyCliAdapter(binary="agy")
    argv = adapter.build_argv(RunRequest(prompt="a; rm -rf /", cwd="/tmp", model="m1",
                                         conversation_id="c9"))
    assert argv[0] == "agy"
    assert argv[1] == "-p"
    assert argv[2] == "a; rm -rf /"  # prompt stays a single argv element; no shell interprets it
    assert "--output-format" in argv and "stream-json" in argv
    assert argv[argv.index("--model") + 1] == "m1"
    assert argv[argv.index("--conversation") + 1] == "c9"


def test_cli_adapter_health_when_binary_missing(monkeypatch):
    monkeypatch.setenv("PATH", "/nonexistent")
    adapter = AgyCliAdapter(binary="agy")
    health = adapter.health()
    assert health["available"] is False
    assert "not found" in health["reason"]


def test_cli_adapter_plan_only_uses_agy_plan_mode(fake_agy):
    adapter = AgyCliAdapter(binary="agy")
    plan = adapter.build_argv(RunRequest(prompt="p", cwd="/tmp", plan_only=True))
    assert plan[plan.index("--mode") + 1] == "plan"
    edit = adapter.build_argv(RunRequest(prompt="p", cwd="/tmp"))
    assert edit[edit.index("--mode") + 1] == "accept-edits"
    for argv in (plan, edit):
        assert "--sandbox" in argv
        # --disable-slash-commands makes `--mode plan` a no-op in agy 1.5.25
        assert "--disable-slash-commands" not in argv
        assert "--dangerously-skip-permissions" not in argv


def test_cli_adapter_prompt_never_starts_with_slash(fake_agy):
    adapter = AgyCliAdapter(binary="agy")
    for prompt in ("/plan x", "  /compact"):
        argv = adapter.build_argv(RunRequest(prompt=prompt, cwd="/tmp"))
        assert not argv[2].lstrip().startswith("/") and prompt in argv[2]


def test_plan_mode_allows_only_readonly_commands_via_session_settings(fake_agy):
    adapter = AgyCliAdapter(binary="agy")
    argv = adapter.build_argv(RunRequest(prompt="p", cwd="/tmp", plan_only=True))
    allow = json.loads(argv[argv.index("--settings") + 1])["permissions"]["allow"]
    assert "command(ls)" in allow and not any(w in a for a in allow for w in ("rm", "touch", "sh", "curl", "git push"))
    assert "--settings" not in adapter.build_argv(RunRequest(prompt="p", cwd="/tmp"))


def test_plan_artifact_reads_only_valid_conversation_ids(tmp_path):
    from antigravity_gateway.adapters.cli import plan_artifact
    cid = "11111111-2222-3333-4444-555555555555"
    d = tmp_path / ".gemini" / "antigravity-cli" / "brain" / cid
    d.mkdir(parents=True)
    (d / "implementation_plan.md").write_text("PLAN")
    assert plan_artifact(cid, str(tmp_path)) == "PLAN"
    assert plan_artifact("../../etc/passwd", str(tmp_path)) is None
    assert plan_artifact(None, str(tmp_path)) is None
