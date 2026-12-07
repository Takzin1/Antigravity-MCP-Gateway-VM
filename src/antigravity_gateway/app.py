"""Server entry point.

HTTP mode (default):  agw-server --host 127.0.0.1 --port 8765
    Serves REST under /api/* and MCP (Streamable HTTP) under /mcp.

stdio mode:           agw-server --stdio
    Serves MCP over stdio for clients that spawn the gateway as a
    subprocess. Identity comes from AGW_AGENT_TOKEN (and the token must
    belong to an agent defined in the config file).
"""

from __future__ import annotations

import argparse
import os

from .config import load_config
from .mcp_server import build_mcp, current_identity
from .service import TaskService


def main() -> None:
    parser = argparse.ArgumentParser(prog="agw-server", description="Antigravity MCP Gateway")
    parser.add_argument("--config", default=None, help="Path to config.yaml (default: $AGW_CONFIG or ./config.yaml)")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--stdio", action="store_true", help="Serve MCP over stdio instead of HTTP")
    args = parser.parse_args()

    config = load_config(args.config)

    if args.stdio:
        service = TaskService(config)
        token = os.environ.get("AGW_AGENT_TOKEN")
        identity = service.auth.authenticate(token)
        current_identity.set(identity)
        service.start()
        try:
            build_mcp(service).run(transport="stdio")
        finally:
            service.stop()
        return

    import uvicorn

    from .rest_api import create_app

    uvicorn.run(create_app(config), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
