"""Antigravity MCP Gateway.

Exposes Google Antigravity (via the official `agy` CLI headless mode,
the `agy acp` Agent Client Protocol server, or the google-antigravity
Python SDK) behind an MCP + REST gateway with per-agent authentication,
project whitelisting, human-in-the-loop approvals, git-worktree
isolation, rate limiting, budgets and audit logging.
"""

__version__ = "0.1.0"
