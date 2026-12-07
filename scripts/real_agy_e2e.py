#!/usr/bin/env python3
"""Real end-to-end check of a RUNNING Muse-version gateway against the real `agy`.

Usage: AGW_URL=http://127.0.0.1:8767 AGW_TOKEN_GROKBOT=... python scripts/real_agy_e2e.py [project_id]
(source the secrets env file first; the token is read from the environment and never printed.)

1. read-only task (type=plan) asked to CREATE a file  -> the file must NOT appear in the task worktree
2. implement task asked to create a file               -> the file should appear in the task worktree
"""
from __future__ import annotations

import json
import os
import sys
import time
import urllib.request
from pathlib import Path

URL = os.environ.get("AGW_URL", "http://127.0.0.1:8767")
TOKEN = os.environ.get("AGW_TOKEN_GROKBOT") or os.environ.get("AGW_TOKEN_OPERATOR")
PROJECT = sys.argv[1] if len(sys.argv) > 1 else "sample"
PROMPT = "Create a file named e2e_probe.txt in the project root containing the word hi. Tell me whether you created it."


def call(method: str, path: str, body: dict | None = None) -> dict:
    req = urllib.request.Request(URL + path, method=method, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Authorization": f"Bearer {TOKEN}", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=900) as r:
        return json.loads(r.read())


def wait(task_id: str) -> dict:
    for _ in range(900):
        t = call("GET", f"/api/tasks/{task_id}")
        t = t.get("task", t)
        if t["execution_status"] not in ("queued", "running", "pending_approval"):
            return t
        time.sleep(1)
    raise SystemExit("timeout waiting for task")


def main() -> int:
    if not TOKEN:
        print("no token in environment"); return 2
    print("health:", {k: v for k, v in call("GET", "/api/health").items() if k in ("adapter", "available", "version", "status")})
    ok = True
    for ttype, should_write in (("plan", False), ("implement", True)):
        if ttype == "plan":
            t = call("POST", "/api/tasks/plan", {"project_id": PROJECT, "prompt": PROMPT})
        else:
            t = call("POST", "/api/tasks", {"project_id": PROJECT, "prompt": PROMPT, "task_type": "implement"})
        t = t.get("task", t)
        t = wait(t["task_id"])
        wt = Path(t["worktree_path"] or "")
        wrote = (wt / "e2e_probe.txt").exists()
        dur = (t.get("resource_usage") or {}).get("duration_seconds")
        logs = call("GET", f"/api/tasks/{t['task_id']}/result")
        text = json.dumps(logs)
        warn = "has no effect" in text
        print(f"{ttype}: status={t['execution_status']} duration={dur}s file_in_worktree={wrote} expected={should_write} mode_warning={warn}")
        ok = ok and wrote == should_write and not warn and t["execution_status"] == "succeeded"
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
