"""SQLite persistence for tasks and the audit log."""

from __future__ import annotations

import json
import sqlite3
import threading
import time
import uuid
from pathlib import Path

TASK_FIELDS = [
    "task_id",
    "requesting_agent",
    "project_id",
    "task_type",
    "priority",
    "execution_status",
    "approval_status",
    "git_branch",
    "worktree_path",
    "prompt",
    "parent_task_id",
    "depth",
    "conversation_id",
    "model",
    "result_text",
    "error",
    "logs",
    "resource_usage",
    "created_at",
    "started_at",
    "finished_at",
]


def _now() -> float:
    return time.time()


class TaskStore:
    """Thread-safe SQLite store. One connection, serialized by a lock."""

    def __init__(self, db_path: str):
        Path(db_path).parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._lock = threading.Lock()
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS tasks (
                    task_id TEXT PRIMARY KEY,
                    requesting_agent TEXT NOT NULL,
                    project_id TEXT NOT NULL,
                    task_type TEXT NOT NULL,
                    priority TEXT NOT NULL DEFAULT 'normal',
                    execution_status TEXT NOT NULL DEFAULT 'queued',
                    approval_status TEXT NOT NULL DEFAULT 'not_required',
                    git_branch TEXT,
                    worktree_path TEXT,
                    prompt TEXT NOT NULL,
                    parent_task_id TEXT,
                    depth INTEGER NOT NULL DEFAULT 0,
                    conversation_id TEXT,
                    model TEXT,
                    result_text TEXT,
                    error TEXT,
                    logs TEXT NOT NULL DEFAULT '[]',
                    resource_usage TEXT NOT NULL DEFAULT '{}',
                    created_at REAL NOT NULL,
                    started_at REAL,
                    finished_at REAL
                );
                CREATE TABLE IF NOT EXISTS audit_log (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    ts REAL NOT NULL,
                    agent_id TEXT,
                    action TEXT NOT NULL,
                    task_id TEXT,
                    project_id TEXT,
                    detail TEXT NOT NULL DEFAULT '{}'
                );
                """
            )
            self._conn.commit()

    # -- tasks ---------------------------------------------------------
    def create_task(self, **fields) -> dict:
        task = {
            "task_id": "task_" + uuid.uuid4().hex[:16],
            "execution_status": "queued",
            "approval_status": "not_required",
            "priority": "normal",
            "depth": 0,
            "logs": "[]",
            "resource_usage": "{}",
            "created_at": _now(),
            "started_at": None,
            "finished_at": None,
            "git_branch": None,
            "worktree_path": None,
            "parent_task_id": None,
            "conversation_id": None,
            "model": None,
            "result_text": None,
            "error": None,
        }
        task.update(fields)
        for key in ("logs", "resource_usage"):
            if isinstance(task.get(key), (dict, list)):
                task[key] = json.dumps(task[key], ensure_ascii=False)
        cols = [c for c in TASK_FIELDS if c in task]
        with self._lock:
            self._conn.execute(
                f"INSERT INTO tasks ({','.join(cols)}) VALUES ({','.join('?' * len(cols))})",
                [task[c] for c in cols],
            )
            self._conn.commit()
        return self.get_task(task["task_id"])

    def get_task(self, task_id: str) -> dict | None:
        with self._lock:
            row = self._conn.execute("SELECT * FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
        return self._row_to_dict(row) if row else None

    def update_task(self, task_id: str, **fields) -> dict | None:
        if not fields:
            return self.get_task(task_id)
        fields = {
            k: (json.dumps(v, ensure_ascii=False) if k in ("logs", "resource_usage")
                and isinstance(v, (dict, list)) else v)
            for k, v in fields.items()
        }
        cols = [c for c in fields if c in TASK_FIELDS]
        with self._lock:
            self._conn.execute(
                f"UPDATE tasks SET {','.join(c + '=?' for c in cols)} WHERE task_id = ?",
                [fields[c] for c in cols] + [task_id],
            )
            self._conn.commit()
        return self.get_task(task_id)

    def append_log(self, task_id: str, entry: dict) -> None:
        task = self.get_task(task_id)
        if task is None:
            return
        logs = task["logs"]
        logs.append({"ts": _now(), **entry})
        # Keep the log bounded; full fidelity lives in the audit trail / adapter stream.
        logs = logs[-2000:]
        self.update_task(task_id, logs=json.dumps(logs, ensure_ascii=False))

    def list_tasks(self, *, agent_id: str | None = None, project_id: str | None = None,
                   status: str | None = None, limit: int = 50) -> list[dict]:
        q = "SELECT * FROM tasks WHERE 1=1"
        args: list = []
        if agent_id:
            q += " AND requesting_agent = ?"
            args.append(agent_id)
        if project_id:
            q += " AND project_id = ?"
            args.append(project_id)
        if status:
            q += " AND execution_status = ?"
            args.append(status)
        q += " ORDER BY created_at ASC LIMIT ?"
        args.append(limit)
        with self._lock:
            rows = self._conn.execute(q, args).fetchall()
        return [self._row_to_dict(r) for r in rows]

    def count_tasks(self, *, agent_id: str, since: float | None = None,
                    statuses: list[str] | None = None) -> int:
        q = "SELECT COUNT(*) AS n FROM tasks WHERE requesting_agent = ?"
        args: list = [agent_id]
        if since is not None:
            q += " AND created_at >= ?"
            args.append(since)
        if statuses:
            q += f" AND execution_status IN ({','.join('?' * len(statuses))})"
            args.extend(statuses)
        with self._lock:
            row = self._conn.execute(q, args).fetchone()
        return int(row["n"])

    # -- audit ---------------------------------------------------------
    def audit(self, agent_id: str | None, action: str, *, task_id: str | None = None,
              project_id: str | None = None, detail: dict | None = None) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO audit_log (ts, agent_id, action, task_id, project_id, detail) VALUES (?,?,?,?,?,?)",
                (_now(), agent_id, action, task_id, project_id, json.dumps(detail or {}, ensure_ascii=False)),
            )
            self._conn.commit()

    def list_audit(self, limit: int = 100) -> list[dict]:
        with self._lock:
            rows = self._conn.execute("SELECT * FROM audit_log ORDER BY id DESC LIMIT ?", (limit,)).fetchall()
        out = []
        for r in rows:
            d = dict(r)
            d["detail"] = json.loads(d["detail"] or "{}")
            out.append(d)
        return out

    @staticmethod
    def _row_to_dict(row: sqlite3.Row) -> dict:
        d = dict(row)
        d["logs"] = json.loads(d.get("logs") or "[]")
        d["resource_usage"] = json.loads(d.get("resource_usage") or "{}")
        return d

    @staticmethod
    def public_task(task: dict) -> dict:
        """Shape returned to clients (prompt/logs included, internal fields kept minimal)."""
        return {k: task.get(k) for k in TASK_FIELDS}
