"""Gateway error taxonomy.

Every failure surfaced by an MCP tool or a REST endpoint carries one of
these stable machine-readable codes so that calling agents can react
programmatically instead of parsing prose.
"""

from __future__ import annotations


class GatewayError(Exception):
    code: str = "GATEWAY_ERROR"
    http_status: int = 500

    def __init__(self, message: str, *, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.details = details or {}

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "details": self.details}}


class UnauthenticatedError(GatewayError):
    code = "UNAUTHENTICATED"
    http_status = 401


class ForbiddenError(GatewayError):
    code = "FORBIDDEN"
    http_status = 403


class ProjectNotAllowedError(GatewayError):
    code = "PROJECT_NOT_ALLOWED"
    http_status = 403


class NotFoundError(GatewayError):
    code = "NOT_FOUND"
    http_status = 404


class ValidationError(GatewayError):
    code = "VALIDATION_ERROR"
    http_status = 422


class ConflictError(GatewayError):
    code = "CONFLICT"
    http_status = 409


class RateLimitedError(GatewayError):
    code = "RATE_LIMITED"
    http_status = 429


class BudgetExceededError(GatewayError):
    code = "BUDGET_EXCEEDED"
    http_status = 429


class RecursionLimitError(GatewayError):
    code = "RECURSION_LIMIT"
    http_status = 422


class ApprovalRequiredError(GatewayError):
    code = "APPROVAL_REQUIRED"
    http_status = 409


class InjectionBlockedError(GatewayError):
    code = "PROMPT_INJECTION_BLOCKED"
    http_status = 422


class AdapterUnavailableError(GatewayError):
    code = "ADAPTER_UNAVAILABLE"
    http_status = 503


class ExecutionFailedError(GatewayError):
    code = "EXECUTION_FAILED"
    http_status = 502


class ExecutionTimeoutError(GatewayError):
    code = "EXECUTION_TIMEOUT"
    http_status = 504
