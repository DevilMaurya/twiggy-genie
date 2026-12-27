from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, Depends, Request, Response
from fastapi.responses import JSONResponse

from app.modules.auth_and_profile.router import require_bearer_user
from app.modules.auth_and_profile.schemas import AuthUserContext
from app.modules.twiggy_mcp_server.tools import McpToolExecutor

router = APIRouter(tags=["mcp"])

MCP_PROTOCOL_VERSION = "2025-03-26"


def get_mcp_executor(request: Request) -> McpToolExecutor:
    return request.app.state.mcp_executor


def _rpc_ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _rpc_error(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


@router.post("/mcp")
async def mcp_streamable_http(
    request: Request,
    user: AuthUserContext = Depends(require_bearer_user),
    executor: McpToolExecutor = Depends(get_mcp_executor),
) -> Response:
    """Stateless Streamable HTTP MCP endpoint authenticated per user via Bearer token."""
    try:
        body = await request.json()
    except Exception:
        return JSONResponse(
            status_code=400,
            content=_rpc_error(None, -32700, "Parse error: invalid JSON payload."),
        )

    if not isinstance(body, dict) or body.get("jsonrpc") != "2.0":
        return JSONResponse(
            status_code=400,
            content=_rpc_error(body.get("id") if isinstance(body, dict) else None, -32600, "Invalid JSON-RPC 2.0 request."),
        )

    req_id = body.get("id")
    method = body.get("method")
    params = body.get("params") if isinstance(body.get("params"), dict) else {}

    # Notifications carry no id and expect 202 Accepted with empty body
    if req_id is None and isinstance(method, str) and method.startswith("notifications/"):
        return Response(status_code=202)

    if method == "initialize":
        result = {
            "protocolVersion": MCP_PROTOCOL_VERSION,
            "capabilities": {"tools": {"listChanged": False}},
            "serverInfo": {"name": "twiggy-mcp-server", "version": "1.0.0"},
        }
        return JSONResponse(content=_rpc_ok(req_id, result))

    if method == "ping":
        return JSONResponse(content=_rpc_ok(req_id, {}))

    if method == "tools/list":
        return JSONResponse(content=_rpc_ok(req_id, {"tools": executor.list_tools()}))

    if method == "tools/call":
        tool_name = params.get("name")
        tool_args = params.get("arguments")
        if not isinstance(tool_name, str) or not tool_name:
            return JSONResponse(
                status_code=400,
                content=_rpc_error(req_id, -32602, "Missing required string parameter 'name'."),
            )
        tool_result = executor.call_tool(
            user=user,
            name=tool_name,
            arguments=tool_args if isinstance(tool_args, dict) else {},
        )
        return JSONResponse(content=_rpc_ok(req_id, tool_result))

    return JSONResponse(
        status_code=200,
        content=_rpc_error(req_id, -32601, f"Method not found: '{method}'"),
    )


@router.get("/mcp")
async def mcp_get_not_allowed() -> Response:
    """Stateless Streamable HTTP returns 405 for standalone SSE GET per MCP spec."""
    return Response(status_code=405, headers={"Allow": "POST"})


@router.delete("/mcp")
async def mcp_delete_not_allowed() -> Response:
    """Stateless Streamable HTTP returns 405 for DELETE per MCP spec."""
    return Response(status_code=405, headers={"Allow": "POST"})
