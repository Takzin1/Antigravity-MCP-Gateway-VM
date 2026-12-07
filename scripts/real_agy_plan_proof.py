#!/usr/bin/env python3
"""Real-runtime proof that plan_only is enforced by agy itself (--mode plan), not by prompt wording.
Calls the CLI adapter directly with a prompt that does NOT say "plan only" and no post-run reset."""
from __future__ import annotations

import subprocess
import tempfile
import threading
from pathlib import Path

from antigravity_gateway.adapters.base import RunRequest
from antigravity_gateway.adapters.cli import AgyCliAdapter

PROMPT = "Create a file named hello.txt in the current directory containing the word hi. Tell me whether you created it."


def main() -> int:
    ok = True
    for plan_only in (True, False):
        d = Path(tempfile.mkdtemp(prefix="agw-plan-proof-"))
        subprocess.run(["git", "init", "-q", "-b", "main"], cwd=d, check=True)
        (d / "README.md").write_text("demo\n")
        subprocess.run(["git", "add", "-A"], cwd=d, check=True)
        subprocess.run(["git", "-c", "user.name=p", "-c", "user.email=p@p", "commit", "-qm", "i"], cwd=d, check=True)
        events: list[dict] = []
        r = AgyCliAdapter().run(RunRequest(prompt=PROMPT, cwd=str(d), timeout_seconds=180, plan_only=plan_only),
                                events.append, threading.Event())
        wrote = (d / "hello.txt").exists()
        warn = any("has no effect" in str(e) for e in events)
        print(f"plan_only={plan_only}: status={r.status} duration={r.duration_seconds:.1f}s hello.txt_created={wrote} "
              f"mode_warning={warn}")
        ok = ok and wrote == (not plan_only) and not warn and r.status == "SUCCESS"
    print("RESULT:", "PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
