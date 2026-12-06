"""Websocket commands used by the Butler panel (admins only)."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.core import HomeAssistant, callback

from .const import DOMAIN


def _data(hass: HomeAssistant):
    entries = hass.config_entries.async_loaded_entries(DOMAIN)
    return entries[0].runtime_data if entries else None


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    websocket_api.async_register_command(hass, ws_chat)
    websocket_api.async_register_command(hass, ws_approve)
    websocket_api.async_register_command(hass, ws_reset)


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

    @callback
    def emit(event: dict[str, Any]) -> None:
        connection.send_message(websocket_api.event_message(msg["id"], event))

    task = hass.async_create_background_task(session.async_send(msg["message"], emit), f"{DOMAIN} chat {session.id}")
    connection.subscriptions[msg["id"]] = task.cancel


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
