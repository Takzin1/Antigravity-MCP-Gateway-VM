import asyncio

from antigravity_gateway.mcp_server import build_mcp, current_identity
from tests.conftest import identity

EXPECTED_TOOLS = {
    "antigravity_health",
    "antigravity_projects",
    "antigravity_submit",
    "antigravity_plan",
    "antigravity_status",
    "antigravity_result",
    "antigravity_test",
    "antigravity_diff",
    "antigravity_cancel",
    "antigravity_approve",
}


def test_all_tools_registered_with_schemas(service):
    mcp = build_mcp(service)
    tools = asyncio.run(mcp.list_tools())
    by_name = {t.name: t for t in tools}
    assert EXPECTED_TOOLS <= set(by_name)
    submit_schema = by_name["antigravity_submit"].inputSchema
    assert "project_id" in submit_schema["properties"]
    assert "prompt" in submit_schema["properties"]
    assert set(submit_schema["required"]) >= {"project_id", "task_type", "prompt"}


def test_tool_call_roundtrip(service):
    mcp = build_mcp(service)
    token = current_identity.set(identity("tester"))
    try:
        async def _call():
            health = await mcp.call_tool("antigravity_health", {})
            projects = await mcp.call_tool("antigravity_projects", {})
            planned = await mcp.call_tool(
                "antigravity_plan", {"project_id": "demo", "prompt": "Plan it"})
            return health, projects, planned

        health, projects, planned = asyncio.run(_call())
    finally:
        current_identity.reset(token)
    health_text = str(health)
    assert "antigravity-mcp-gateway" in health_text
    assert "demo" in str(projects)
    assert "succeeded" in str(planned)


def test_tool_error_carries_gateway_code(service):
    import pytest
    from mcp.server.fastmcp.exceptions import ToolError

    mcp = build_mcp(service)
    token = current_identity.set(identity("tester"))
    try:
        async def _call():
            return await mcp.call_tool("antigravity_status", {"task_id": "task_missing"})

        with pytest.raises(ToolError) as excinfo:
            asyncio.run(_call())
    finally:
        current_identity.reset(token)
    assert "NOT_FOUND" in str(excinfo.value)
