"""Task orchestration service.

Single entry point used by both the MCP tools and the REST API, so every
security control (auth, project whitelist, injection scan, budgets,
recursion cap, approvals) applies identically on both surfaces.
"""

from __future__ import annotations

import subprocess
import threading
import time

from .adapters import build_adapter
from .adapters.base import RunRequest
from .config import GatewayConfig
from .db import TaskStore
from .errors import (
    AdapterUnavailableError,
    ApprovalRequiredError,
    BudgetExceededError,
    ConflictError,
    InjectionBlockedError,
    NotFoundError,
    RecursionLimitError,
    ValidationError,
)
from .security import AgentIdentity, Authenticator, RateLimiter, scan_prompt
from .worktree import WorktreeManager

PRIORITY_ORDER = {"critical": 0, "high": 1, "normal": 2, "low": 3}
TASK_TYPES = ["plan", "implement", "test", "review", "docs", "deploy", "destructive", "other"]
TERMINAL_STATUSES = {"succeeded", "failed", "cancelled", "timed_out", "rejected"}


class TaskService:
    def __init__(self, config: GatewayConfig):
        self.config = config
        self.store = TaskStore(config.db_path)
        self.auth = Authenticator(config)
        self.rate_limiter = RateLimiter()
        self.worktrees = WorktreeManager(config.worktree_root)
        self.adapter = build_adapter(config)
        self._cancel_events: dict[str, threading.Event] = {}
        self._cancel_lock = threading.Lock()
        self._active: set[str] = set()
        self._active_lock = threading.Lock()
        self._dispatcher_stop = threading.Event()
        self._dispatcher: threading.Thread | None = None

    # ------------------------------------------------------------------
    # lifecycle
    # ------------------------------------------------------------------
    def start(self) -> None:
        if self._dispatcher is None:
            self._dispatcher = threading.Thread(target=self._dispatch_loop, daemon=True,
                                                name="agw-dispatcher")
            self._dispatcher.start()

    def stop(self) -> None:
        self._dispatcher_stop.set()

    # ------------------------------------------------------------------
    # helpers
    # ------------------------------------------------------------------
    def _rate_check(self, identity: AgentIdentity) -> None:
        agent_cfg = self.config.agent(identity.agent_id)
        limit = agent_cfg.rate_limit_per_minute if agent_cfg else 30
        self.rate_limiter.check(identity.agent_id, limit)

    def _guard(self, identity: AgentIdentity, tool: str, project_id: str | None = None) -> None:
        self._rate_check(identity)
        self.auth.authorize_tool(identity, tool)
        if project_id is not None:
            if self.config.project(project_id) is None:
                raise NotFoundError(f"Unknown project: {project_id}")
            self.auth.authorize_project(identity, project_id)

    def _visible_task(self, identity: AgentIdentity, task_id: str) -> dict:
        task = self.store.get_task(task_id)
        if task is None:
            raise NotFoundError(f"Unknown task: {task_id}")
        if task["requesting_agent"] != identity.agent_id and not (
            identity.can_approve or identity.role == "admin"
        ):
            # Do not leak existence of other agents' tasks.
            raise NotFoundError(f"Unknown task: {task_id}")
        return task

    def _depth_of(self, parent_task_id: str | None) -> int:
        depth = 0
        current = parent_task_id
        seen: set[str] = set()
        while current:
            if current in seen:
                raise ValidationError("Cycle detected in parent task chain")
            seen.add(current)
            parent = self.store.get_task(current)
            if parent is None:
                raise NotFoundError(f"Unknown parent task: {current}")
            depth += 1
            current = parent.get("parent_task_id")
        return depth

    def _check_budgets(self, identity: AgentIdentity) -> None:
        cfg = self.config.agent(identity.agent_id)
        if cfg is None:
            return
        day_start = time.time() - (time.time() % 86400)
        today = self.store.count_tasks(agent_id=identity.agent_id, since=day_start)
        if today >= cfg.daily_task_budget:
            raise BudgetExceededError(
                f"Daily task budget exhausted for '{identity.agent_id}' ({cfg.daily_task_budget}/day)"
            )
        running = self.store.count_tasks(agent_id=identity.agent_id, statuses=["running"])
        if running >= cfg.max_concurrent_tasks:
            raise BudgetExceededError(
                f"Concurrent task limit reached for '{identity.agent_id}' ({cfg.max_concurrent_tasks})"
            )

    # ------------------------------------------------------------------
    # read operations
    # ------------------------------------------------------------------
    def health(self, identity: AgentIdentity) -> dict:
        self._guard(identity, "antigravity_health")
        adapter_health = self.adapter.health()
        self.store.audit(identity.agent_id, "health")
        return {
            "gateway": "antigravity-mcp-gateway",
            "version": __import__("antigravity_gateway").__version__,
            "agent": identity.agent_id,
            "adapter": adapter_health,
            "projects_configured": [p.id for p in self.config.projects],
            "approval_required_for": self.config.require_approval_for,
            "limits": {
                "max_recursion_depth": self.config.max_recursion_depth,
                "default_timeout_seconds": self.config.default_timeout_seconds,
                "max_timeout_seconds": self.config.max_timeout_seconds,
            },
        }

    def list_projects(self, identity: AgentIdentity) -> dict:
        self._guard(identity, "antigravity_projects")
        projects = []
        for p in self.config.projects:
            if identity.allows_project(p.id):
                projects.append({
                    "id": p.id,
                    "description": p.description,
                    "path": p.path,
                    "has_test_command": p.test_command is not None,
                    "allowed_task_types": p.allowed_task_types,
                })
        self.store.audit(identity.agent_id, "projects.list")
        return {"projects": projects}

    def status(self, identity: AgentIdentity, task_id: str) -> dict:
        self._guard(identity, "antigravity_status")
        task = self._visible_task(identity, task_id)
        return TaskStore.public_task(task)

    def result(self, identity: AgentIdentity, task_id: str) -> dict:
        self._guard(identity, "antigravity_result")
        task = self._visible_task(identity, task_id)
        out = TaskStore.public_task(task)
        out["logs"] = task["logs"][-50:]
        return out

    # ------------------------------------------------------------------
    # submission
    # ------------------------------------------------------------------
    def submit(self, identity: AgentIdentity, *, project_id: str, task_type: str, prompt: str,
               priority: str = "normal", parent_task_id: str | None = None,
               model: str | None = None, timeout_seconds: int | None = None,
               _tool: str | None = "antigravity_submit") -> dict:
        if _tool is not None:
            self._guard(identity, _tool, project_id)
        else:
            # Caller (plan) already performed its own tool/project guard.
            if self.config.project(project_id) is None:
                raise NotFoundError(f"Unknown project: {project_id}")
            self.auth.authorize_project(identity, project_id)
        project = self.config.project(project_id)
        assert project is not None
        if task_type not in TASK_TYPES:
            raise ValidationError(f"task_type must be one of {TASK_TYPES}")
        if task_type not in project.allowed_task_types:
            raise ValidationError(f"Task type '{task_type}' is not allowed for project '{project_id}'")
        if priority not in PRIORITY_ORDER:
            raise ValidationError(f"priority must be one of {sorted(PRIORITY_ORDER)}")
        if not prompt or not prompt.strip():
            raise ValidationError("prompt must not be empty")
        if len(prompt) > self.config.max_prompt_chars:
            raise ValidationError(f"prompt exceeds {self.config.max_prompt_chars} characters")
        scan = scan_prompt(prompt)
        if scan.suspicious:
            self.store.audit(identity.agent_id, "submit.injection_scan", project_id=project_id,
                             detail={"findings": scan.findings})
            if self.config.injection_guard_mode == "block":
                raise InjectionBlockedError(
                    "Prompt rejected by injection guard", details={"findings": scan.findings}
                )
        depth = self._depth_of(parent_task_id)
        if depth > self.config.max_recursion_depth:
            raise RecursionLimitError(
                f"Recursion depth {depth} exceeds limit {self.config.max_recursion_depth}"
            )
        self._check_budgets(identity)
        timeout = timeout_seconds or self.config.default_timeout_seconds
        if timeout <= 0 or timeout > self.config.max_timeout_seconds:
            raise ValidationError(f"timeout_seconds must be within 1..{self.config.max_timeout_seconds}")

        needs_approval = task_type in self.config.require_approval_for
        task = self.store.create_task(
            requesting_agent=identity.agent_id,
            project_id=project_id,
            task_type=task_type,
            priority=priority,
            prompt=prompt,
            parent_task_id=parent_task_id,
            depth=depth,
            model=model,
            approval_status="pending" if needs_approval else "not_required",
            execution_status="awaiting_approval" if needs_approval else "queued",
            resource_usage={"timeout_seconds": timeout},
        )
        self.store.audit(identity.agent_id, "submit", task_id=task["task_id"], project_id=project_id,
                         detail={"task_type": task_type, "priority": priority,
                                 "approval": task["approval_status"]})
        return TaskStore.public_task(task)

    def approve(self, identity: AgentIdentity, task_id: str, *, approved: bool,
                note: str = "") -> dict:
        self._rate_check(identity)
        self.auth.authorize_tool(identity, "antigravity_approve")
        if not identity.can_approve:
            raise ApprovalRequiredError("This agent is not allowed to approve tasks")
        task = self.store.get_task(task_id)
        if task is None:
            raise NotFoundError(f"Unknown task: {task_id}")
        if task["execution_status"] != "awaiting_approval":
            raise ConflictError(f"Task {task_id} is not awaiting approval (status={task['execution_status']})")
        if approved:
            task = self.store.update_task(task_id, approval_status="approved",
                                          execution_status="queued")
        else:
            task = self.store.update_task(task_id, approval_status="rejected",
                                          execution_status="rejected",
                                          finished_at=time.time(),
                                          error=f"Rejected by {identity.agent_id}: {note}".strip())
        self.store.audit(identity.agent_id, "approve" if approved else "reject",
                         task_id=task_id, project_id=task["project_id"], detail={"note": note})
        return TaskStore.public_task(task)

    # ------------------------------------------------------------------
    # synchronous plan (read-only intent; still isolated in a worktree)
    # ------------------------------------------------------------------
    def plan(self, identity: AgentIdentity, *, project_id: str, prompt: str,
             model: str | None = None) -> dict:
        self._guard(identity, "antigravity_plan", project_id)
        task = self.submit(identity, project_id=project_id, task_type="plan",
                           prompt=prompt, model=model, _tool=None)
        if task["execution_status"] == "awaiting_approval":
            raise ApprovalRequiredError(
                f"Plan task {task['task_id']} requires human approval before execution"
            )
        # Plans execute inline so the caller gets the plan in one round trip.
        self._run_task(task["task_id"], plan_only=True)
        return self.result(identity, task["task_id"])

    # ------------------------------------------------------------------
    # test & diff inside the task worktree
    # ------------------------------------------------------------------
    def _worktree_of(self, identity: AgentIdentity, task_id: str) -> tuple[dict, str]:
        task = self._visible_task(identity, task_id)
        worktree = task.get("worktree_path")
        if not worktree:
            raise ConflictError(f"Task {task_id} has no worktree yet (status={task['execution_status']})")
        return task, worktree

    def diff(self, identity: AgentIdentity, task_id: str) -> dict:
        self._guard(identity, "antigravity_diff")
        task, worktree = self._worktree_of(identity, task_id)
        project = self.config.project(task["project_id"])
        assert project is not None
        out = self.worktrees.diff(task["project_id"], worktree)
        self.store.audit(identity.agent_id, "diff", task_id=task_id, project_id=task["project_id"])
        return {"task_id": task_id, "branch": task.get("git_branch"), **out}

    def test(self, identity: AgentIdentity, task_id: str, timeout_seconds: int = 600) -> dict:
        self._guard(identity, "antigravity_test")
        task, worktree = self._worktree_of(identity, task_id)
        project = self.config.project(task["project_id"])
        assert project is not None
        if not project.test_command:
            raise ValidationError(
                f"No test_command configured for project '{project.id}'. "
                "Test commands are allow-listed per project in gateway config; "
                "callers cannot supply arbitrary commands."
            )
        started = time.time()
        try:
            proc = subprocess.run(
                project.test_command, cwd=worktree, capture_output=True, text=True,
                timeout=min(timeout_seconds, self.config.max_timeout_seconds),
            )
            output = (proc.stdout or "") + (proc.stderr or "")
            returncode = proc.returncode
            timed_out = False
        except subprocess.TimeoutExpired as exc:
            output = ((exc.stdout or b"").decode() if isinstance(exc.stdout, bytes) else (exc.stdout or "")) + \
                     ((exc.stderr or b"").decode() if isinstance(exc.stderr, bytes) else (exc.stderr or ""))
            returncode = -1
            timed_out = True
        self.store.audit(identity.agent_id, "test", task_id=task_id, project_id=task["project_id"],
                         detail={"returncode": returncode})
        return {
            "task_id": task_id,
            "command": project.test_command,
            "returncode": returncode,
            "passed": returncode == 0,
            "timed_out": timed_out,
            "duration_seconds": round(time.time() - started, 3),
            "output": output[-20000:],
        }

    # ------------------------------------------------------------------
    # cancellation
    # ------------------------------------------------------------------
    def cancel(self, identity: AgentIdentity, task_id: str) -> dict:
        self._guard(identity, "antigravity_cancel")
        task = self._visible_task(identity, task_id)
        status = task["execution_status"]
        if status in TERMINAL_STATUSES:
            raise ConflictError(f"Task {task_id} is already {status}")
        if status in ("queued", "awaiting_approval"):
            task = self.store.update_task(task_id, execution_status="cancelled",
                                          finished_at=time.time(), error="cancelled before start")
        else:  # running
            with self._cancel_lock:
                event = self._cancel_events.get(task_id)
            if event is not None:
                event.set()
            task = self.store.update_task(task_id, error="cancellation requested")
        self.store.audit(identity.agent_id, "cancel", task_id=task_id,
                         project_id=task["project_id"])
        return TaskStore.public_task(self.store.get_task(task_id))

    # ------------------------------------------------------------------
    # execution engine
    # ------------------------------------------------------------------
    def _dispatch_loop(self) -> None:
        while not self._dispatcher_stop.is_set():
            try:
                self._dispatch_once()
            except Exception:  # noqa: BLE001 - dispatcher must survive task errors
                pass
            self._dispatcher_stop.wait(0.25)

    def _dispatch_once(self) -> None:
        running = self.store.list_tasks(status="running", limit=200)
        busy_projects = {t["project_id"] for t in running}
        running_by_agent: dict[str, int] = {}
        for t in running:
            running_by_agent[t["requesting_agent"]] = running_by_agent.get(t["requesting_agent"], 0) + 1
        queued = self.store.list_tasks(status="queued", limit=200)
        queued.sort(key=lambda t: (PRIORITY_ORDER.get(t["priority"], 2), t["created_at"]))
        for task in queued:
            agent_cfg = self.config.agent(task["requesting_agent"])
            if agent_cfg and running_by_agent.get(task["requesting_agent"], 0) >= agent_cfg.max_concurrent_tasks:
                continue
            if self.config.exclusive_project_lock and task["project_id"] in busy_projects:
                continue
            busy_projects.add(task["project_id"])
            running_by_agent[task["requesting_agent"]] = running_by_agent.get(task["requesting_agent"], 0) + 1
            threading.Thread(target=self._run_task, args=(task["task_id"],),
                             kwargs={"plan_only": task["task_type"] == "plan"},
                             daemon=True, name=f"agw-run-{task['task_id']}").start()

    def _run_task(self, task_id: str, *, plan_only: bool = False) -> None:
        with self._active_lock:
            if task_id in self._active:
                return
            self._active.add(task_id)
        try:
            self._run_task_inner(task_id, plan_only=plan_only)
        finally:
            with self._active_lock:
                self._active.discard(task_id)

    def _run_task_inner(self, task_id: str, *, plan_only: bool = False) -> None:
        task = self.store.get_task(task_id)
        if task is None or task["execution_status"] in TERMINAL_STATUSES:
            return
        project = self.config.project(task["project_id"])
        if project is None:
            self.store.update_task(task_id, execution_status="failed",
                                   error="project no longer configured", finished_at=time.time())
            return
        cancel_event = threading.Event()
        with self._cancel_lock:
            self._cancel_events[task_id] = cancel_event
        self.store.update_task(task_id, execution_status="running", started_at=time.time())
        try:
            worktree_path, branch = self.worktrees.create(task["project_id"], project.path, task_id)
            self.store.update_task(task_id, worktree_path=worktree_path, git_branch=branch)

            def on_event(event: dict) -> None:
                self.store.append_log(task_id, event)

            timeout = int((task.get("resource_usage") or {}).get("timeout_seconds")
                          or self.config.default_timeout_seconds)
            prompt = task["prompt"]
            if plan_only:
                prompt = (
                    "PLAN ONLY. Do not modify any files, do not run destructive commands. "
                    "Produce a concrete implementation plan for the following request.\n\n" + prompt
                )
            request = RunRequest(prompt=prompt, cwd=worktree_path, timeout_seconds=timeout,
                                 model=task.get("model"),
                                 conversation_id=task.get("conversation_id"),
                                 plan_only=plan_only)
            result = self.adapter.run(request, on_event, cancel_event)
            if plan_only:
                # Second layer: agy runs with --mode plan, but discard any stray file change anyway.
                for cmd in (["git", "checkout", "--", "."], ["git", "clean", "-fdq"]):
                    subprocess.run(cmd, cwd=worktree_path, capture_output=True, timeout=60)
            status_map = {"SUCCESS": "succeeded", "CANCELLED": "cancelled",
                          "TIMEOUT": "timed_out", "ERROR": "failed"}
            usage = dict(result.usage or {})
            usage.update({
                "duration_seconds": result.duration_seconds,
                "num_turns": result.num_turns,
                "timeout_seconds": timeout,
                "adapter": self.adapter.kind,
            })
            self.store.update_task(
                task_id,
                execution_status=status_map.get(result.status, "failed"),
                result_text=result.response or None,
                error=result.error,
                conversation_id=result.conversation_id,
                resource_usage=usage,
                finished_at=time.time(),
            )
            self.store.audit(task["requesting_agent"], "task.finished", task_id=task_id,
                             project_id=task["project_id"],
                             detail={"status": result.status, "adapter": self.adapter.kind})
        except AdapterUnavailableError as exc:
            self.store.update_task(task_id, execution_status="failed", error=exc.message,
                                   finished_at=time.time())
            self.store.audit(task["requesting_agent"], "task.adapter_unavailable",
                             task_id=task_id, project_id=task["project_id"])
        except Exception as exc:  # noqa: BLE001
            self.store.update_task(task_id, execution_status="failed",
                                   error=f"{type(exc).__name__}: {exc}",
                                   finished_at=time.time())
        finally:
            with self._cancel_lock:
                self._cancel_events.pop(task_id, None)
