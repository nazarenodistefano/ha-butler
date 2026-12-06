"""A small MCP endpoint so Claude Code (in the add-on) can use Home Assistant's tools.

Stateless Streamable HTTP: every JSON-RPC request gets a JSON reply. Each
tool call goes through the Butler session's approval rules, so a change waits
for "Approva" in the panel exactly as with the other providers.

Authentication: a random secret created when the integration starts, sent to
the add-on with each chat. The session header ties the call to the chat that
the person is watching.
"""

from __future__ import annotations

import hmac
import logging
from typing import Any

from aiohttp import web

from homeassistant.components.http import HomeAssistantView
from homeassistant.core import HomeAssistant

from .const import DOMAIN, MCP_PATH, VERSION

_LOGGER = logging.getLogger(__name__)

SESSION_HEADER = "X-Butler-Session"
DEFAULT_PROTOCOL = "2025-06-18"


def _ok(req_id: Any, result: dict[str, Any]) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "result": result}


def _err(req_id: Any, code: int, message: str) -> dict[str, Any]:
    return {"jsonrpc": "2.0", "id": req_id, "error": {"code": code, "message": message}}


class ButlerMcpView(HomeAssistantView):
    """POST JSON-RPC here."""

    url = MCP_PATH
    name = f"api:{DOMAIN}:mcp"
    requires_auth = False  # checked below with the integration's own secret

    def __init__(self, hass: HomeAssistant) -> None:
        self.hass = hass

    def _data(self):
        entries = self.hass.config_entries.async_loaded_entries(DOMAIN)
        return entries[0].runtime_data if entries else None

    async def get(self, request: web.Request) -> web.Response:
        return web.Response(status=405)

    async def post(self, request: web.Request) -> web.Response:
        data = self._data()
        auth = request.headers.get("Authorization", "")
        if data is None or not hmac.compare_digest(auth, f"Bearer {data.mcp_secret}"):
            return web.Response(status=401)
        session = data.sessions.get(request.headers.get(SESSION_HEADER, ""))
        try:
            body = await request.json()
        except ValueError:
            return self.json(_err(None, -32700, "Parse error"))

        if isinstance(body, list):
            replies = [r for r in [await self._handle(session, m) for m in body] if r is not None]
            return self.json(replies) if replies else web.Response(status=202)
        reply = await self._handle(session, body)
        return self.json(reply) if reply is not None else web.Response(status=202)

    async def _handle(self, session, msg: dict[str, Any]) -> dict[str, Any] | None:
        method = msg.get("method", "")
        req_id = msg.get("id")
        if req_id is None:  # notification
            return None
        params = msg.get("params") or {}
        if method == "initialize":
            return _ok(
                req_id,
                {
                    "protocolVersion": params.get("protocolVersion", DEFAULT_PROTOCOL),
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": {"name": "ha-butler", "version": VERSION},
                },
            )
        if method == "ping":
            return _ok(req_id, {})
        if session is None:
            return _err(req_id, -32002, "Nessuna chat Butler attiva per questa richiesta")
        if method == "tools/list":
            specs = await session.async_tool_specs()
            return _ok(
                req_id,
                {"tools": [{"name": s.name, "description": s.description, "inputSchema": s.schema} for s in specs]},
            )
        if method == "tools/call":
            name = params.get("name", "")
            args = params.get("arguments") or {}
            content, is_error = await session.async_external_call(name, args)
            return _ok(req_id, {"content": [{"type": "text", "text": content}], "isError": is_error})
        return _err(req_id, -32601, f"Method not found: {method}")
