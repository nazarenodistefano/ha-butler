"""Claude on the person's Claude subscription, through the official Claude Code.

Anthropic allows third-party tools to use a Claude subscription only by
running the unmodified Claude Code program, signed in through Anthropic's own
login. The "HA Butler Claude Code" add-on does exactly that: it runs
`claude -p` and streams its output back here. Claude Code reaches Home
Assistant's tools through this integration's MCP endpoint (mcp_server.py),
which applies the same approval rules as every other provider.
"""

from __future__ import annotations

import json
import logging
from typing import TYPE_CHECKING, Any
import uuid

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .const import MCP_PATH
from .providers import ProviderError

if TYPE_CHECKING:
    from .agent import ButlerSession, Emit

_LOGGER = logging.getLogger(__name__)

CHAT_TIMEOUT = aiohttp.ClientTimeout(total=None, sock_read=900)


async def async_check_bridge(hass: HomeAssistant, url: str, token: str) -> dict[str, Any]:
    """Ask the add-on whether it is running and signed in."""
    session = async_get_clientsession(hass)
    async with session.get(
        f"{url.rstrip('/')}/health",
        headers={"Authorization": f"Bearer {token}"},
        timeout=aiohttp.ClientTimeout(total=15),
    ) as resp:
        if resp.status == 401:
            raise ProviderError("Token dell'add-on non valido")
        resp.raise_for_status()
        return await resp.json()


async def _async_bridge_post(hass: HomeAssistant, url: str, token: str, path: str, body: dict) -> dict[str, Any]:
    session = async_get_clientsession(hass)
    async with session.post(
        f"{url.rstrip('/')}{path}",
        json=body,
        headers={"Authorization": f"Bearer {token}"},
        timeout=aiohttp.ClientTimeout(total=120),
    ) as resp:
        if resp.status == 401:
            raise ProviderError("Token dell'add-on non valido")
        data = await resp.json(content_type=None)
        if resp.status >= 400 and resp.status != 409:
            raise ProviderError(data.get("error") or f"HTTP {resp.status}")
        return data


async def async_login_start(hass: HomeAssistant, url: str, token: str) -> str:
    """Start the Claude sign-in in the add-on; returns the claude.ai link to open."""
    return (await _async_bridge_post(hass, url, token, "/login/start", {}))["url"]


async def async_login_code(hass: HomeAssistant, url: str, token: str, code: str) -> bool:
    """Give the add-on the code claude.ai showed; True once signed in."""
    return bool((await _async_bridge_post(hass, url, token, "/login/code", {"code": code})).get("logged_in"))


class ClaudeCodeProvider:
    """Claude Code runs the whole tool loop; we only forward and stream."""

    runs_own_loop = True

    def __init__(self, hass: HomeAssistant, url: str, token: str, model: str, mcp_secret: str) -> None:
        self.hass = hass
        self.url = url.rstrip("/")
        self.token = token
        self.model = model
        self.mcp_secret = mcp_secret
        self.claude_session_id = str(uuid.uuid4())
        self._started = False

    async def async_run(self, session: ButlerSession, text: str, system: str, emit: Emit) -> None:
        payload = {
            "message": text,
            "system": system,
            "model": self.model or None,
            "session_id": self.claude_session_id,
            "resume": self._started,
            "mcp": {"path": MCP_PATH, "token": self.mcp_secret, "butler_session": session.id},
        }
        http = async_get_clientsession(self.hass)
        try:
            async with http.post(
                f"{self.url}/chat",
                json=payload,
                headers={"Authorization": f"Bearer {self.token}"},
                timeout=CHAT_TIMEOUT,
            ) as resp:
                if resp.status == 401:
                    raise ProviderError("Token dell'add-on Claude Code non valido")
                if resp.status != 200:
                    raise ProviderError(f"L'add-on Claude Code ha risposto {resp.status}")
                self._started = True
                async for raw in resp.content:
                    line = raw.decode(errors="replace").strip()
                    if line:
                        self._handle(line, emit)
        except aiohttp.ClientError as err:
            raise ProviderError("Impossibile contattare l'add-on Claude Code: è avviato?") from err

    def _handle(self, line: str, emit: Emit) -> None:
        try:
            event = json.loads(line)
        except json.JSONDecodeError:
            return
        kind = event.get("type")
        if kind == "assistant":
            for block in event.get("message", {}).get("content", []):
                if block.get("type") == "text" and block.get("text"):
                    emit({"type": "text", "text": block["text"]})
        elif kind == "result" and event.get("is_error"):
            emit({"type": "error", "message": _result_error(event)})
        elif kind == "bridge_error":
            emit({"type": "error", "message": event.get("message", "Errore dell'add-on Claude Code")})


def _result_error(event: dict[str, Any]) -> str:
    text = str(event.get("result") or event.get("subtype") or "")
    lowered = text.lower()
    if "login" in lowered or "auth" in lowered or "credential" in lowered:
        return "Claude Code non è collegato al tuo account: apri l'add-on e fai il login"
    if "limit" in lowered:
        return f"Limite di utilizzo del tuo piano Claude raggiunto: {text}"
    return f"Claude Code si è fermato con un errore: {text}"[:500]
