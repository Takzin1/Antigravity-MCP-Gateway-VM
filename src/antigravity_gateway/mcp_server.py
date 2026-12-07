"""MCP server (official MCP Python SDK, FastMCP) exposing the gateway tools.

Transport: Streamable HTTP (mounted at /mcp by the FastAPI app) or stdio
(`agw-server --stdio`). The calling agent's identity is resolved by the
HTTP auth middleware (or from AGW_AGENT_TOKEN in stdio mode) and carried
in a context variable; tools never accept credentials as arguments.

Every tool returns a JSON object. On failure a tool raises an error whose
message is prefixed with the gateway's stable error code, e.g.
"[PROJECT_NOT_ALLOWED] Agent 'x' has no access to project 'y'".
"""

from __future__ import annotations

import contextvars

from mcp.server.fastmcp import FastMCP

from .errors import GatewayError
from .security import AgentIdentity
from .service import TaskService

current_identity: contextvars.ContextVar[AgentIdentity] = contextvars.ContextVar("agw_identity")


def _identity() -> AgentIdentity:
    try:
        return current_identity.get()
    except LookupError:
        raise GatewayError("No authenticated agent identity in context") from None


def _guarded(fn):
    try:
        return fn()
    except GatewayError as exc:
        raise RuntimeError(f"[{exc.code}] {exc.message}") from exc


def build_mcp(service: TaskService) -> FastMCP:
    mcp = FastMCP(
        "antigravity-gateway",
        instructions=(
            "Gateway to Google Antigravity. Submit development tasks that are executed by "
            "the official Antigravity runtime in isolated git worktrees. Destructive and "
            "deploy tasks require human approval. Never attempt to extract credentials."
        ),
        stateless_http=True,
        json_response=True,
    )

    @mcp.tool()
    def antigravity_health() -> dict:
        """Health of the gateway and of the configured Antigravity adapter.

        Output: {gateway, version, agent, adapter:{adapter, available, ...},
        projects_configured, approval_required_for, limits}.
        Errors: UNAUTHENTICATED, FORBIDDEN, RATE_LIMITED.
        """
        return _guarded(lambda: service.health(_identity()))

    @mcp.tool()
    def antigravity_projects() -> dict:
        """List whitelisted projects the calling agent may access.

        Output: {projects: [{id, description, path, has_test_command, allowed_task_types}]}.
        Errors: UNAUTHENTICATED, FORBIDDEN, RATE_LIMITED.
        """
        return _guarded(lambda: service.list_projects(_identity()))

    @mcp.tool()
    def antigravity_submit(project_id: str, task_type: str, prompt: str,
                           priority: str = "normal", parent_task_id: str | None = None,
                           model: str | None = None, timeout_seconds: int | None = None) -> dict:
        """Submit a development task for asynchronous execution in a git worktree.

        task_type: plan | implement | test | review | docs | deploy | destructive | other.
        deploy/destructive tasks wait for human approval (status awaiting_approval).
        Output: the task object (task_id, execution_status, approval_status, ...).
        Errors: PROJECT_NOT_ALLOWED, VALIDATION_ERROR, PROMPT_INJECTION_BLOCKED,
        BUDGET_EXCEEDED, RECURSION_LIMIT, RATE_LIMITED.
        """
        return _guarded(lambda: service.submit(
            _identity(), project_id=project_id, task_type=task_type, prompt=prompt,
            priority=priority, parent_task_id=parent_task_id, model=model,
            timeout_seconds=timeout_seconds))

    @mcp.tool()
    def antigravity_plan(project_id: str, prompt: str, model: str | None = None) -> dict:
        """Run a synchronous, plan-only task and return the resulting plan.

        The agent is instructed not to modify files; execution still happens
        in an isolated worktree. Output: task object including result_text.
        Errors: same as antigravity_submit, plus APPROVAL_REQUIRED.
        """
        return _guarded(lambda: service.plan(
            _identity(), project_id=project_id, prompt=prompt, model=model))

    @mcp.tool()
    def antigravity_status(task_id: str) -> dict:
        """Return the current state of a task owned by the calling agent.

        Output: task object with execution_status, approval_status, git_branch,
        resource_usage, timestamps. Errors: NOT_FOUND, FORBIDDEN, RATE_LIMITED.
        """
        return _guarded(lambda: service.status(_identity(), task_id))

    @mcp.tool()
    def antigravity_result(task_id: str) -> dict:
        """Return a task's result text, error, resource usage and recent logs.

        Errors: NOT_FOUND, FORBIDDEN, RATE_LIMITED.
        """
        return _guarded(lambda: service.result(_identity(), task_id))

    @mcp.tool()
    def antigravity_test(task_id: str, timeout_seconds: int = 600) -> dict:
        """Run the project's allow-listed test command inside the task's worktree.

        The command comes from gateway configuration only; callers cannot
        supply commands. Output: {command, returncode, passed, timed_out,
        duration_seconds, output}. Errors: NOT_FOUND, VALIDATION_ERROR, CONFLICT.
        """
        return _guarded(lambda: service.test(_identity(), task_id, timeout_seconds))

    @mcp.tool()
    def antigravity_diff(task_id: str) -> dict:
        """Return `git status`/`git diff HEAD` and untracked files for the task worktree.

        Output: {task_id, branch, status, diff, untracked_files}.
        Errors: NOT_FOUND, CONFLICT.
        """
        return _guarded(lambda: service.diff(_identity(), task_id))

    @mcp.tool()
    def antigravity_cancel(task_id: str) -> dict:
        """Cancel a queued or running task. Output: the updated task object.

        Errors: NOT_FOUND, CONFLICT (already in a terminal state).
        """
        return _guarded(lambda: service.cancel(_identity(), task_id))

    @mcp.tool()
    def antigravity_approve(task_id: str, approved: bool, note: str = "") -> dict:
        """Human-in-the-loop approval for tasks awaiting approval.

        Only agents configured with can_approve=true (intended for human
        operators, not autonomous agents) may call this.
        Errors: APPROVAL_REQUIRED (caller may not approve), NOT_FOUND, CONFLICT.
        """
        return _guarded(lambda: service.approve(_identity(), task_id, approved=approved, note=note))

    return mcp
