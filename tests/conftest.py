from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from antigravity_gateway.config import GatewayConfig  # noqa: E402
from antigravity_gateway.security import AgentIdentity  # noqa: E402
from antigravity_gateway.service import TaskService  # noqa: E402


def _git(args: list[str], cwd: Path) -> None:
    subprocess.run(["git", *args], cwd=cwd, check=True, capture_output=True, text=True)


@pytest.fixture()
def demo_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "demo-repo"
    repo.mkdir()
    _git(["init", "-q", "-b", "main"], repo)
    _git(["config", "user.email", "test@example.com"], repo)
    _git(["config", "user.name", "Gateway Test"], repo)
    (repo / "app.py").write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    (repo / "test_app.py").write_text(
        "from app import add\n\n\ndef test_add():\n    assert add(1, 2) == 3\n", encoding="utf-8"
    )
    _git(["add", "."], repo)
    _git(["commit", "-q", "-m", "initial"], repo)
    return repo


@pytest.fixture()
def config(tmp_path: Path, demo_repo: Path) -> GatewayConfig:
    return GatewayConfig(
        adapter="mock",
        db_path=str(tmp_path / "gw.db"),
        worktree_root=str(tmp_path / "worktrees"),
        projects=[{
            "id": "demo",
            "path": str(demo_repo),
            "description": "demo project",
            "test_command": [sys.executable, "-m", "pytest", "-q"],
        }],
        agents=[
            {"id": "tester", "token": "test-token", "role": "agent",
             "tools": ["*"], "projects": ["demo"], "can_approve": False,
             "rate_limit_per_minute": 1000, "daily_task_budget": 100, "max_concurrent_tasks": 4},
            {"id": "operator", "token": "op-token", "role": "admin",
             "tools": ["*"], "projects": ["demo"], "can_approve": True,
             "rate_limit_per_minute": 1000, "daily_task_budget": 100, "max_concurrent_tasks": 4},
            {"id": "limited", "token": "limited-token", "role": "agent",
             "tools": ["antigravity_projects"], "projects": [], "can_approve": False,
             "rate_limit_per_minute": 1000, "daily_task_budget": 100, "max_concurrent_tasks": 1},
        ],
    )


@pytest.fixture()
def service(config: GatewayConfig) -> TaskService:
    return TaskService(config)


def identity(agent_id: str, *, tools=None, projects=None, can_approve=False, role="agent") -> AgentIdentity:
    return AgentIdentity(
        agent_id=agent_id,
        role=role,
        tools=tools if tools is not None else ["*"],
        projects=projects if projects is not None else ["demo"],
        can_approve=can_approve,
    )


@pytest.fixture()
def tester() -> AgentIdentity:
    return identity("tester")


@pytest.fixture()
def operator() -> AgentIdentity:
    return identity("operator", can_approve=True, role="admin")
