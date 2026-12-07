"""Git worktree isolation.

Each task executes inside its own `git worktree` on a dedicated branch
(`agw/<task_id>`), so concurrent agents never share a working directory.
Git operations for a given project are serialized with a per-project lock;
combined with the dispatcher's exclusive-project mode this prevents two
tasks from mutating the same project state at once.

All git invocations use fixed argv arrays (no shell).
"""

from __future__ import annotations

import subprocess
import threading
from pathlib import Path

from .errors import ExecutionFailedError, ValidationError


def _git(args: list[str], cwd: str | None = None, check: bool = True) -> subprocess.CompletedProcess:
    proc = subprocess.run(
        ["git", *args], cwd=cwd, capture_output=True, text=True, timeout=120
    )
    if check and proc.returncode != 0:
        raise ExecutionFailedError(
            f"git {' '.join(args[:3])} failed: {proc.stderr.strip()[:500]}"
        )
    return proc


class WorktreeManager:
    def __init__(self, root: str):
        self._root = Path(root)
        self._root.mkdir(parents=True, exist_ok=True)
        self._locks: dict[str, threading.Lock] = {}
        self._locks_guard = threading.Lock()

    def _project_lock(self, project_id: str) -> threading.Lock:
        with self._locks_guard:
            return self._locks.setdefault(project_id, threading.Lock())

    def is_git_repo(self, path: str) -> bool:
        proc = _git(["rev-parse", "--is-inside-work-tree"], cwd=path, check=False)
        return proc.returncode == 0 and proc.stdout.strip() == "true"

    def create(self, project_id: str, project_path: str, task_id: str) -> tuple[str, str]:
        """Create a worktree for the task. Returns (worktree_path, branch)."""
        if not self.is_git_repo(project_path):
            raise ValidationError(f"Project path is not a git repository: {project_path}")
        branch = f"agw/{task_id}"
        dest = self._root / project_id / task_id
        with self._project_lock(project_id):
            if dest.exists():
                return str(dest), branch
            dest.parent.mkdir(parents=True, exist_ok=True)
            # Branch from the project's current HEAD; the branch is unique per task.
            _git(["worktree", "add", "-b", branch, str(dest), "HEAD"], cwd=project_path)
        return str(dest), branch

    def diff(self, project_id: str, worktree_path: str) -> dict:
        with self._project_lock(project_id):
            status = _git(["status", "--porcelain"], cwd=worktree_path).stdout
            # Include both staged and unstaged changes plus untracked file names.
            diff = _git(["diff", "HEAD"], cwd=worktree_path, check=False).stdout
            untracked = _git(["ls-files", "--others", "--exclude-standard"], cwd=worktree_path).stdout
        return {
            "status": status,
            "diff": diff,
            "untracked_files": [ln for ln in untracked.splitlines() if ln.strip()],
        }

    def remove(self, project_id: str, project_path: str, worktree_path: str) -> None:
        with self._project_lock(project_id):
            if Path(worktree_path).exists():
                _git(["worktree", "remove", "--force", worktree_path], cwd=project_path, check=False)
            _git(["worktree", "prune"], cwd=project_path, check=False)
