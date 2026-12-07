"""Websocket commands used by the Butler panel (admins only)."""

from __future__ import annotations

from typing import Any

import probatio as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from . import ha_mcp_setup
from .const import DOMAIN
from .ha_mcp_setup import HaMcpSetupError


def _data(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_chat)
    websocket_api.async_register_command(hass, ws_approve)
    websocket_api.async_register_command(hass, ws_reset)
    websocket_api.async_register_command(hass, ws_session)
    websocket_api.async_register_command(hass, ws_info)
    websocket_api.async_register_command(hass, ws_ha_mcp_status)
    websocket_api.async_register_command(hass, ws_ha_mcp_install)
    websocket_api.async_register_command(hass, ws_ha_mcp_configure)


PROVIDER_LABELS = {
    "claude_code": "Abbonamento Claude",
    "chatgpt": "Using ChatGPT plan",
    "anthropic": "Claude (API key)",
    "openai": "OpenAI (API key)",
    "local": "Modello locale",
}


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/info"})
@websocket_api.require_admin
@callback
def ws_info(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Which provider and model the panel is talking to."""
    data = _data(hass)
    if data is None:
        connection.send_result(msg["id"], {"configured": False})
        return
    connection.send_result(
        msg["id"],
        {
            "configured": True,
            "provider": data.provider,
            "label": PROVIDER_LABELS.get(data.provider, data.provider),
            "model": data.model,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ha_butler/chat",
        vol.Required("message"): vol.All(str, vol.Length(min=1, max=20000)),
        vol.Optional("session_id"): str,
    }
)
@websocket_api.require_admin
@websocket_api.async_response
async def ws_chat(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Send a message; events stream back on this subscription until "done"."""
    data = _data(hass)
    if data is None:
        connection.send_error(msg["id"], "not_configured", "HA Butler non è configurato")
        return
    session = data.sessions.get(msg.get("session_id", ""))
    if session is None:
        session = data.new_session(hass, connection.user.id)
    connection.send_result(msg["id"], {"session_id": session.id})
    connection.send_message(websocket_api.event_message(msg["id"], {"type": "session", "session_id": session.id}))
    session.begin(msg["message"])
    _follow(connection, msg["id"], session)
    # The run is not tied to the page: leaving the panel only stops the updates.
    hass.async_create_background_task(session.async_run_message(msg["message"]), f"{DOMAIN} chat {session.id}")


def _follow(connection: websocket_api.ActiveConnection, msg_id: int, session) -> None:
    """Send this session's events on a subscription until "done" or unsubscribe."""
    remove = None

    @callback
    def emit(event: dict[str, Any]) -> None:
        connection.send_message(websocket_api.event_message(msg_id, event))
        if event.get("type") == "done" and remove:
            remove()

    connection.subscriptions[msg_id] = remove = session.listen(emit)


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/session", vol.Required("session_id"): str})
@websocket_api.require_admin
@callback
def ws_session(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Resume a conversation: send what happened so far, then follow it if running."""
    data = _data(hass)
    session = data.sessions.get(msg["session_id"]) if data else None
    if session is None:
        connection.send_error(msg["id"], "not_found", "Conversazione non più disponibile")
        return
    connection.send_result(msg["id"])
    connection.send_message(
        websocket_api.event_message(
            msg["id"], {"type": "snapshot", "transcript": session.transcript, "busy": session.busy}
        )
    )
    if session.busy:
        _follow(connection, msg["id"], session)
    else:
        connection.send_message(websocket_api.event_message(msg["id"], {"type": "done", "session_id": session.id}))


@websocket_api.websocket_command(
    {
        vol.Required("type"): "ha_butler/approve",
        vol.Required("request_id"): str,
        vol.Required("approved"): bool,
    }
)
@websocket_api.require_admin
@callback
def ws_approve(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Approve or reject a proposed change."""
    data = _data(hass)
    ok = bool(data and data.approvals.answer(msg["request_id"], msg["approved"]))
    if ok:
        connection.send_result(msg["id"])
    else:
        connection.send_error(msg["id"], "not_found", "Richiesta scaduta o già gestita")


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/reset", vol.Required("session_id"): str})
@websocket_api.require_admin
@callback
def ws_reset(hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]) -> None:
    """Forget a conversation."""
    data = _data(hass)
    if data:
        data.sessions.pop(msg["session_id"], None)
    connection.send_result(msg["id"])


async def _ha_mcp_reply(connection: websocket_api.ActiveConnection, msg_id: int, job) -> None:
    try:
        connection.send_result(msg_id, await job)
    except HaMcpSetupError as err:
        connection.send_error(msg_id, "ha_mcp_setup_failed", str(err))


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/ha_mcp/status"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ha_mcp_status(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Whether ha-mcp is installed, loaded and configured."""
    await _ha_mcp_reply(connection, msg["id"], ha_mcp_setup.async_status(hass))


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/ha_mcp/install"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ha_mcp_install(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Download ha-mcp into custom_components (a restart loads it)."""
    await _ha_mcp_reply(connection, msg["id"], ha_mcp_setup.async_install(hass))


@websocket_api.websocket_command({vol.Required("type"): "ha_butler/ha_mcp/configure"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ha_mcp_configure(
    hass: HomeAssistant, connection: websocket_api.ActiveConnection, msg: dict[str, Any]
) -> None:
    """Create ha-mcp's local server entry with a token of this administrator."""
    await _ha_mcp_reply(connection, msg["id"], ha_mcp_setup.async_configure(hass, connection.user.id))
