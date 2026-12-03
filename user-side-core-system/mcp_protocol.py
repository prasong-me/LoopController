from __future__ import annotations

import json
from typing import Any

from core import AccessDenied, CoreError, UserSideCore

SUPPORTED_PROTOCOL_VERSIONS = ("2025-03-26", "2024-11-05")
SERVER_INFO = {"name": "user-side-core-system", "version": "1.2.0"}

TOOL_DEFINITIONS: list[dict[str, Any]] = [
    {
        "name": "list_registry",
        "description": "Return all nine registry metadata fields without reading raw file contents.",
        "inputSchema": {
            "type": "object",
            "properties": {},
            "additionalProperties": False,
        },
    },
    {
        "name": "read_exact",
        "description": "Return the complete verified UTF-8 source file without summarization.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string", "description": "Stable file identifier."},
                "version": {"type": "integer", "description": "1-based file version."},
            },
            "required": ["file_id", "version"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_range",
        "description": "Return the requested verified source line range.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "version": {"type": "integer"},
                "line_start": {"type": "integer"},
                "line_end": {"type": "integer"},
            },
            "required": ["file_id", "version", "line_start", "line_end"],
            "additionalProperties": False,
        },
    },
    {
        "name": "verify_hash",
        "description": "Verify the vault bytes against the registry SHA-256.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "version": {"type": "integer"},
            },
            "required": ["file_id", "version"],
            "additionalProperties": False,
        },
    },
    {
        "name": "propose_update",
        "description": "Store an AI proposal under pending/ only; direct vault writes are rejected.",
        "inputSchema": {
            "type": "object",
            "properties": {
                "file_id": {"type": "string"},
                "filename": {"type": "string"},
                "content": {"type": "string"},
                "target_path": {"type": ["string", "null"]},
                "source_type": {"type": "string", "default": "ai_proposal"},
            },
            "required": ["file_id", "filename", "content"],
            "additionalProperties": False,
        },
    },
]


def _jsonrpc_result(req_id: Any, result: Any) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _jsonrpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


def _call_tool(core: UserSideCore, name: str, args: dict[str, Any]) -> dict[str, Any]:
    try:
        if name == "list_registry":
            payload = core.list_registry()
            text = json.dumps(payload, ensure_ascii=False)
        elif name == "read_exact":
            text = core.read_exact(str(args["file_id"]), int(args["version"])).decode("utf-8")
        elif name == "read_range":
            payload = core.read_range(
                str(args["file_id"]),
                int(args["version"]),
                int(args["line_start"]),
                int(args["line_end"]),
            )
            text = json.dumps(payload, ensure_ascii=False)
        elif name == "verify_hash":
            payload = core.verify_hash(str(args["file_id"]), int(args["version"]))
            text = json.dumps(payload, ensure_ascii=False)
        elif name == "propose_update":
            payload = core.propose_update(
                str(args["file_id"]),
                str(args["filename"]),
                str(args["content"]),
                args.get("target_path"),
                str(args.get("source_type") or "ai_proposal"),
            )
            text = json.dumps(payload, ensure_ascii=False)
        else:
            raise KeyError(f"Unknown tool: {name}")
        return {"content": [{"type": "text", "text": text}], "isError": False}
    except (AccessDenied, CoreError, ValueError, TypeError, KeyError, UnicodeDecodeError) as exc:
        return {"content": [{"type": "text", "text": f"{type(exc).__name__}: {exc}"}], "isError": True}


def handle_single_request(core: UserSideCore, msg: Any) -> dict[str, Any] | None:
    if not isinstance(msg, dict) or msg.get("jsonrpc") != "2.0":
        return _jsonrpc_error(None, -32600, "Invalid JSON-RPC 2.0 request")

    method = msg.get("method")
    req_id = msg.get("id")
    params = msg.get("params") or {}
    is_notification = "id" not in msg

    if not isinstance(method, str) or not method:
        return None if is_notification else _jsonrpc_error(req_id, -32600, "Missing method")

    if method.startswith("notifications/"):
        return None

    if method == "initialize":
        requested_version = params.get("protocolVersion") if isinstance(params, dict) else None
        version = requested_version if requested_version in SUPPORTED_PROTOCOL_VERSIONS else "2024-11-05"
        return _jsonrpc_result(req_id, {
            "protocolVersion": version,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": SERVER_INFO,
        })

    if method == "ping":
        return _jsonrpc_result(req_id, {})

    if method == "tools/list":
        return _jsonrpc_result(req_id, {"tools": TOOL_DEFINITIONS})

    if method == "tools/call":
        if not isinstance(params, dict) or not isinstance(params.get("name"), str):
            return _jsonrpc_error(req_id, -32602, "Invalid params: 'name' is required")
        tool_name = params["name"]
        tool_args = params.get("arguments") or {}
        if not isinstance(tool_args, dict):
            return _jsonrpc_error(req_id, -32602, "Invalid params: 'arguments' must be an object")
        known = {t["name"] for t in TOOL_DEFINITIONS}
        if tool_name not in known:
            return _jsonrpc_error(req_id, -32602, f"Unknown tool: {tool_name}")
        return _jsonrpc_result(req_id, _call_tool(core, tool_name, tool_args))

    return None if is_notification else _jsonrpc_error(req_id, -32601, f"Method not found: {method}")


def handle_jsonrpc_message(core: UserSideCore, payload: Any) -> Any:
    if isinstance(payload, list):
        if not payload:
            return _jsonrpc_error(None, -32600, "Empty batch")
        responses = [r for item in payload if (r := handle_single_request(core, item)) is not None]
        return responses if responses else None
    return handle_single_request(core, payload)
