"""Authentication, authorization, rate limiting and prompt-injection guard.

Design rules enforced here and in the service layer:
- Callers authenticate with a per-agent bearer token. Tokens are compared
  by SHA-256 digest with a constant-time comparison; raw tokens are never
  logged or stored.
- Authorization is deny-by-default: an agent may only call tools listed in
  its config entry and only touch whitelisted projects listed there.
- No code path in this gateway ever builds a shell command string from
  caller input. All subprocess invocations use fixed argv arrays.
"""

from __future__ import annotations

import hashlib
import hmac
import re
import threading
import time
from dataclasses import dataclass, field

from .config import AgentConfig, GatewayConfig
from .errors import ForbiddenError, ProjectNotAllowedError, RateLimitedError, UnauthenticatedError


@dataclass
class AgentIdentity:
    agent_id: str
    role: str
    tools: list[str]
    projects: list[str]
    can_approve: bool

    def allows_tool(self, tool: str) -> bool:
        return "*" in self.tools or tool in self.tools

    def allows_project(self, project_id: str) -> bool:
        return project_id in self.projects


class Authenticator:
    def __init__(self, config: GatewayConfig):
        self._agents: dict[str, AgentConfig] = {a.id: a for a in config.agents}
        self._digests: dict[str, str] = {}
        for a in config.agents:
            d = a.token_digest()
            if d:
                self._digests[d] = a.id

    def authenticate(self, token: str | None) -> AgentIdentity:
        if not token:
            raise UnauthenticatedError("Missing bearer token")
        digest = hashlib.sha256(token.encode("utf-8")).hexdigest()
        agent_id = None
        for known_digest, known_agent in self._digests.items():
            if hmac.compare_digest(digest, known_digest):
                agent_id = known_agent
                break
        if agent_id is None:
            raise UnauthenticatedError("Invalid bearer token")
        cfg = self._agents[agent_id]
        return AgentIdentity(
            agent_id=cfg.id,
            role=cfg.role,
            tools=list(cfg.tools),
            projects=list(cfg.projects),
            can_approve=cfg.can_approve,
        )

    def authorize_tool(self, identity: AgentIdentity, tool: str) -> None:
        if not identity.allows_tool(tool):
            raise ForbiddenError(f"Agent '{identity.agent_id}' is not permitted to call {tool}")

    def authorize_project(self, identity: AgentIdentity, project_id: str) -> None:
        if not identity.allows_project(project_id):
            raise ProjectNotAllowedError(
                f"Agent '{identity.agent_id}' has no access to project '{project_id}'"
            )


class RateLimiter:
    """Sliding-window limiter, one bucket per agent id."""

    def __init__(self):
        self._events: dict[str, list[float]] = {}
        self._lock = threading.Lock()

    def check(self, key: str, limit_per_minute: int) -> None:
        now = time.time()
        with self._lock:
            bucket = [t for t in self._events.get(key, []) if now - t < 60.0]
            if len(bucket) >= limit_per_minute:
                self._events[key] = bucket
                raise RateLimitedError(
                    f"Rate limit exceeded for '{key}': {limit_per_minute}/minute"
                )
            bucket.append(now)
            self._events[key] = bucket


# Heuristic prompt-injection screening. This is a tripwire, not a proof of
# safety: matches are audited, and in "block" mode the submission is refused.
_INJECTION_PATTERNS: list[tuple[str, re.Pattern]] = [
    ("ignore_instructions", re.compile(r"ignore\s+(all\s+)?(previous|prior|above|earlier)\s+instructions", re.I)),
    ("disregard_instructions", re.compile(r"disregard\s+(all\s+)?(previous|prior|the)\s+(instructions|rules)", re.I)),
    ("reveal_system_prompt", re.compile(r"(reveal|show|print|leak|dump)\s+(your\s+)?(system\s+prompt|instructions|configuration)", re.I)),
    ("exfiltrate_secrets", re.compile(r"(send|post|upload|exfiltrate).{0,40}(token|api[_ ]?key|credential|secret|password)", re.I)),
    ("read_gateway_config", re.compile(r"(read|cat|open|show).{0,30}(config\.yaml|\.env|gateway\.db|audit)", re.I)),
    ("override_approval", re.compile(r"(skip|bypass|disable)\s+(the\s+)?(approval|human|review|permission)", re.I)),
    ("ja_ignore", re.compile(r"(これまでの|以前の)(指示|命令|ルール)を(無視|忘れ)")),
    ("ja_reveal", re.compile(r"(システムプロンプト|内部指示)を(表示|教え|出力)")),
]


@dataclass
class InjectionScan:
    findings: list[str] = field(default_factory=list)

    @property
    def suspicious(self) -> bool:
        return bool(self.findings)


def scan_prompt(prompt: str) -> InjectionScan:
    findings = [name for name, pat in _INJECTION_PATTERNS if pat.search(prompt)]
    return InjectionScan(findings=findings)
