"""FastAPI application: REST API + mounted MCP (Streamable HTTP) server.

Authentication is enforced by a single ASGI middleware for both surfaces:
every request (except /docs and /openapi.json) needs
`Authorization: Bearer <agent-token>`. The resolved identity is placed in
the ASGI scope and, for MCP requests, in the tool context variable.
"""

from __future__ import annotations

import contextlib

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from .config import GatewayConfig
from .errors import GatewayError, UnauthenticatedError
from .mcp_server import build_mcp, current_identity
from .service import TaskService

PUBLIC_PATHS = ("/docs", "/redoc", "/openapi.json")


class SubmitBody(BaseModel):
    project_id: str
    task_type: str
    prompt: str
    priority: str = "normal"
    parent_task_id: str | None = None
    model: str | None = None
    timeout_seconds: int | None = None


class PlanBody(BaseModel):
    project_id: str
    prompt: str
    model: str | None = None


class ApproveBody(BaseModel):
    approved: bool
    note: str = ""


class TestBody(BaseModel):
    timeout_seconds: int = Field(default=600, ge=1, le=3600)


class BearerAuthMiddleware:
    """Pure ASGI middleware: authenticate once, share identity downstream."""

    def __init__(self, app, service: TaskService):
        self.app = app
        self.service = service

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(PUBLIC_PATHS):
            await self.app(scope, receive, send)
            return
        headers = {k.decode().lower(): v.decode() for k, v in scope.get("headers", [])}
        auth = headers.get("authorization", "")
        token = auth[7:].strip() if auth.lower().startswith("bearer ") else None
        try:
            identity = self.service.auth.authenticate(token)
        except GatewayError as exc:
            response = JSONResponse(exc.to_dict(), status_code=exc.http_status)
            await response(scope, receive, send)
            return
        scope["agw_identity"] = identity
        token_var = current_identity.set(identity)
        try:
            await self.app(scope, receive, send)
        finally:
            current_identity.reset(token_var)


def create_app(config: GatewayConfig) -> FastAPI:
    service = TaskService(config)
    mcp = build_mcp(service)
    mcp_http_app = mcp.streamable_http_app()

    @contextlib.asynccontextmanager
    async def lifespan(_app: FastAPI):
        service.start()
        async with mcp.session_manager.run():
            yield
        service.stop()

    app = FastAPI(
        title="Antigravity MCP Gateway",
        version="0.1.0",
        description="Secured multi-agent gateway to Google Antigravity (MCP + REST).",
        lifespan=lifespan,
    )
    app.state.service = service

    @app.exception_handler(GatewayError)
    async def gateway_error_handler(_request: Request, exc: GatewayError):
        return JSONResponse(exc.to_dict(), status_code=exc.http_status)

    def identity(request: Request):
        ident = request.scope.get("agw_identity")
        if ident is None:
            raise UnauthenticatedError("Missing authenticated identity")
        return ident

    # -- REST endpoints (mirror the MCP tools) --------------------------
    @app.get("/api/health", tags=["gateway"])
    def health(request: Request):
        return service.health(identity(request))

    @app.get("/api/projects", tags=["gateway"])
    def projects(request: Request):
        return service.list_projects(identity(request))

    @app.post("/api/tasks", tags=["tasks"], status_code=201)
    def submit(request: Request, body: SubmitBody):
        return service.submit(identity(request), **body.model_dump())

    @app.post("/api/tasks/plan", tags=["tasks"])
    def plan(request: Request, body: PlanBody):
        return service.plan(identity(request), **body.model_dump())

    @app.get("/api/tasks/{task_id}", tags=["tasks"])
    def status(request: Request, task_id: str):
        return service.status(identity(request), task_id)

    @app.get("/api/tasks/{task_id}/result", tags=["tasks"])
    def result(request: Request, task_id: str):
        return service.result(identity(request), task_id)

    @app.post("/api/tasks/{task_id}/test", tags=["tasks"])
    def run_test(request: Request, task_id: str, body: TestBody | None = None):
        return service.test(identity(request), task_id, (body or TestBody()).timeout_seconds)

    @app.get("/api/tasks/{task_id}/diff", tags=["tasks"])
    def diff(request: Request, task_id: str):
        return service.diff(identity(request), task_id)

    @app.post("/api/tasks/{task_id}/cancel", tags=["tasks"])
    def cancel(request: Request, task_id: str):
        return service.cancel(identity(request), task_id)

    @app.post("/api/tasks/{task_id}/approve", tags=["tasks"])
    def approve(request: Request, task_id: str, body: ApproveBody):
        return service.approve(identity(request), task_id,
                               approved=body.approved, note=body.note)

    @app.get("/api/audit", tags=["gateway"])
    def audit(request: Request, limit: int = 100):
        ident = identity(request)
        if not (ident.can_approve or ident.role == "admin"):
            from .errors import ForbiddenError

            raise ForbiddenError("Audit log requires an approver/admin agent")
        return {"entries": service.store.list_audit(limit=limit)}

    # MCP over Streamable HTTP. The FastMCP app itself serves the /mcp path,
    # so it is mounted at the root (after the REST routes) to avoid a
    # trailing-slash redirect on POST /mcp.
    app.mount("/", mcp_http_app)
    app.add_middleware(BearerAuthMiddleware, service=service)
    return app
