from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any

from core import UserSideCore
from mcp_protocol import handle_jsonrpc_message


class BearerAuthASGIMiddleware:
    """Fail-closed bearer authentication for remote MCP ASGI transports."""

    def __init__(self, app, token: str):
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            headers = {k.lower(): v for k, v in scope.get("headers", [])}
            supplied = headers.get(b"authorization", b"").decode("latin1")
            expected = f"Bearer {self.token}"
            if not self.token or supplied != expected:
                body = b'{"detail":"missing or invalid bearer token"}'
                await send({"type": "http.response.start", "status": 401,
                            "headers": [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]})
                await send({"type": "http.response.body", "body": body})
                return
        await self.app(scope, receive, send)


class StandaloneMCPServer:
    """Zero-dependency JSON-RPC 2.0 MCP server fallback when `mcp` package is absent."""

    def __init__(self, root: Path, token: str | None):
        self.core = UserSideCore(root, token)

    def run_stdio(self) -> None:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                resp = {"jsonrpc": "2.0", "id": None, "error": {"code": -32700, "message": "Parse error"}}
            else:
                resp = handle_jsonrpc_message(self.core, payload)
            if resp is not None:
                sys.stdout.write(json.dumps(resp, ensure_ascii=False) + "\n")
                sys.stdout.flush()

    def run(self, transport: str = "stdio") -> None:
        if transport != "stdio":
            raise RuntimeError("Use uvicorn api:app or streamable-http transport for HTTP mode")
        self.run_stdio()


def build_server(root: Path, token: str | None):
    try:
        from mcp.server.fastmcp import FastMCP
    except ImportError:
        return StandaloneMCPServer(root, token)

    core = UserSideCore(root, token)
    mcp = FastMCP("user-side-core-system")

    @mcp.tool()
    def list_registry() -> list[dict[str, Any]]:
        """Return all nine registry metadata fields without reading raw file contents."""
        return core.list_registry()

    @mcp.tool()
    def read_exact(file_id: str, version: int) -> str:
        """Return the complete verified UTF-8 source file without summarization."""
        return core.read_exact(file_id, version).decode("utf-8")

    @mcp.tool()
    def read_range(file_id: str, version: int, line_start: int, line_end: int) -> dict[str, Any]:
        """Return the requested verified source line range."""
        return core.read_range(file_id, version, line_start, line_end)

    @mcp.tool()
    def verify_hash(file_id: str, version: int) -> dict[str, Any]:
        """Verify the vault bytes against the registry SHA-256."""
        return core.verify_hash(file_id, version)

    @mcp.tool()
    def propose_update(file_id: str, filename: str, content: str,
                       target_path: str | None = None,
                       source_type: str = "ai_proposal") -> dict[str, Any]:
        """Store an AI proposal under pending/ only; direct vault writes are rejected."""
        return core.propose_update(file_id, filename, content, target_path, source_type)

    return mcp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--transport", choices=("stdio", "streamable-http", "sse"), default="stdio")
    parser.add_argument("--root", default=os.environ.get("USER_SIDE_CORE_ROOT", str(Path(__file__).resolve().parent)))
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=8001)
    args = parser.parse_args()
    token = os.environ.get("USER_SIDE_CORE_TOKEN")
    if args.transport != "stdio" and not token:
        raise SystemExit("USER_SIDE_CORE_TOKEN is required for remote MCP transports")
    server = build_server(Path(args.root), token)
    if args.transport == "stdio":
        server.run(transport="stdio")
        return
    import uvicorn
    if isinstance(server, StandaloneMCPServer):
        os.environ["USER_SIDE_CORE_ROOT"] = str(args.root)
        os.environ["USER_SIDE_CORE_TOKEN"] = token or ""
        import api
        uvicorn.run(api.app, host=args.host, port=args.port)
        return
    app = server.streamable_http_app() if args.transport == "streamable-http" else server.sse_app()
    uvicorn.run(BearerAuthASGIMiddleware(app, token or ""), host=args.host, port=args.port)


if __name__ == "__main__":
    main()
