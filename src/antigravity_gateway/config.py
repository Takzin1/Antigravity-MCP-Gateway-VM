"""Gateway configuration.

Loaded from a YAML file (path in ``AGW_CONFIG``, default ``./config.yaml``).
Secrets (agent tokens) should be supplied through ``token_env`` indirection
so the config file itself never contains a raw credential.
"""

from __future__ import annotations

import hashlib
import os
from pathlib import Path

import yaml
from pydantic import BaseModel, Field

from .errors import ValidationError

ALL_TOOLS = [
    "antigravity_health",
    "antigravity_projects",
    "antigravity_submit",
    "antigravity_plan",
    "antigravity_status",
    "antigravity_result",
    "antigravity_test",
    "antigravity_diff",
    "antigravity_cancel",
    "antigravity_approve",  # REST + MCP approval action (human-in-the-loop)
]


class ProjectConfig(BaseModel):
    id: str
    path: str = Field(description="Absolute path of the git repository on the gateway host")
    description: str = ""
    # argv array, never a shell string: arbitrary shell execution is prohibited.
    test_command: list[str] | None = Field(
        default=None,
        description="Allow-listed test command as argv (executed without a shell)",
    )
    allowed_task_types: list[str] = Field(
        default_factory=lambda: ["plan", "implement", "test", "review", "docs", "deploy", "destructive", "other"]
    )


class AgentConfig(BaseModel):
    id: str
    token: str | None = Field(default=None, description="Raw token (discouraged; prefer token_env)")
    token_env: str | None = Field(default=None, description="Env var holding the token")
    role: str = "agent"
    tools: list[str] = Field(default_factory=lambda: list(ALL_TOOLS))
    projects: list[str] = Field(default_factory=list, description="Project ids this agent may access; empty = none")
    can_approve: bool = False
    rate_limit_per_minute: int = 30
    daily_task_budget: int = 100
    max_concurrent_tasks: int = 2

    def resolved_token(self) -> str | None:
        if self.token_env:
            return os.environ.get(self.token_env)
        return self.token

    def token_digest(self) -> str | None:
        tok = self.resolved_token()
        if not tok:
            return None
        return hashlib.sha256(tok.encode("utf-8")).hexdigest()


class GatewayConfig(BaseModel):
    adapter: str = Field(default="auto", description="auto | cli | acp | sdk | mock")
    agy_binary: str = "agy"
    db_path: str = "data/gateway.db"
    worktree_root: str = "data/worktrees"
    default_timeout_seconds: int = 900
    max_timeout_seconds: int = 3600
    max_prompt_chars: int = 100_000
    max_recursion_depth: int = 3
    require_approval_for: list[str] = Field(default_factory=lambda: ["deploy", "destructive"])
    injection_guard_mode: str = Field(default="block", description="block | warn | off")
    exclusive_project_lock: bool = Field(
        default=True,
        description="If true, only one task may run per project at a time (queued otherwise)",
    )
    projects: list[ProjectConfig] = Field(default_factory=list)
    agents: list[AgentConfig] = Field(default_factory=list)

    def project(self, project_id: str) -> ProjectConfig | None:
        for p in self.projects:
            if p.id == project_id:
                return p
        return None

    def agent(self, agent_id: str) -> AgentConfig | None:
        for a in self.agents:
            if a.id == agent_id:
                return a
        return None


def load_config(path: str | None = None) -> GatewayConfig:
    cfg_path = Path(path or os.environ.get("AGW_CONFIG", "config.yaml"))
    if cfg_path.exists():
        raw = yaml.safe_load(cfg_path.read_text(encoding="utf-8")) or {}
    else:
        raw = {}
    cfg = GatewayConfig(**raw)
    # Environment overrides for deployment convenience.
    if os.environ.get("AGW_ADAPTER"):
        cfg.adapter = os.environ["AGW_ADAPTER"]
    if os.environ.get("AGW_DB_PATH"):
        cfg.db_path = os.environ["AGW_DB_PATH"]
    base = cfg_path.parent if cfg_path.exists() else Path.cwd()
    for attr in ("db_path", "worktree_root"):
        p = Path(getattr(cfg, attr))
        if not p.is_absolute():
            setattr(cfg, attr, str((base / p).resolve()))
    for proj in cfg.projects:
        if not Path(proj.path).exists():
            raise ValidationError(f"Configured project '{proj.id}' path does not exist: {proj.path}")
    return cfg
