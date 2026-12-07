"""HA Butler: an AI assistant inside Home Assistant."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
import secrets
from typing import Any

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import CoreState, Event, HomeAssistant
from homeassistant.helpers import config_validation as cv

from .agent import ApprovalRegistry, ButlerSession
from .chatgpt import ChatGPTAuth, ChatGPTProvider
from .claude_code import ClaudeCodeProvider
from .const import (
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_BRIDGE_TOKEN,
    CONF_BRIDGE_URL,
    CONF_CONFIRM_DEVICE_CONTROL,
    CONF_HOST_ID,
    CONF_MODEL,
    CONF_PROVIDER,
    DEFAULT_MODELS,
    DOMAIN,
    PANEL_COMPONENT,
    PANEL_URL,
    PROVIDER_CHATGPT,
    PROVIDER_CLAUDE_CODE,
    STATIC_URL,
    VERSION,
)
from .ha_mcp_setup import async_auto_setup
from .mcp_server import ButlerMcpView
from .providers import async_create_client, create_provider
from .websocket_api import async_register_websocket_commands

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
PLATFORMS = [Platform.UPDATE]

type ButlerConfigEntry = ConfigEntry[ButlerData]


@dataclass
class ButlerData:
    """Runtime state of the integration."""

    provider: str
    model: str
    confirm_device_control: bool
    make_provider: Callable[[], Any]
    mcp_secret: str = field(default_factory=lambda: secrets.token_urlsafe(32))
    approvals: ApprovalRegistry = field(default_factory=ApprovalRegistry)
    sessions: dict[str, ButlerSession] = field(default_factory=dict)
    sign_out: Callable[[], Any] | None = None

    def new_session(self, hass: HomeAssistant, user_id: str | None) -> ButlerSession:
        session = ButlerSession(
            hass,
            self.make_provider(),
            self.approvals,
            user_id=user_id,
            confirm_device_control=self.confirm_device_control,
        )
        self.sessions[session.id] = session
        return session


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the websocket commands, MCP endpoint and panel files once."""
    async_register_websocket_commands(hass)
    hass.http.register_view(ButlerMcpView(hass))
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)]
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ButlerConfigEntry) -> bool:
    """Set up from a config entry."""
    settings = {**entry.data, **entry.options}
    provider = settings[CONF_PROVIDER]
    model = settings.get(CONF_MODEL) or DEFAULT_MODELS.get(provider, "")
    data: ButlerData

    if provider == PROVIDER_CHATGPT:
        auth = ChatGPTAuth(hass, settings[CONF_HOST_ID])
        await auth.async_access_token()  # fails early if the sign-in expired
        make = lambda: ChatGPTProvider(hass, auth, model)  # noqa: E731
        sign_out = auth.async_sign_out
    elif provider == PROVIDER_CLAUDE_CODE:
        make = lambda: ClaudeCodeProvider(  # noqa: E731
            hass, settings[CONF_BRIDGE_URL], settings[CONF_BRIDGE_TOKEN], model, data.mcp_secret
        )
        sign_out = None
    else:
        client = await async_create_client(hass, provider, settings.get(CONF_API_KEY), settings.get(CONF_BASE_URL))
        make = lambda: create_provider(provider, client, model)  # noqa: E731
        sign_out = None

    data = ButlerData(
        provider=provider,
        model=model,
        confirm_device_control=settings.get(CONF_CONFIRM_DEVICE_CONTROL, False),
        make_provider=make,
        sign_out=sign_out,
    )
    entry.runtime_data = data

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL,
        webcomponent_name=PANEL_COMPONENT,
        sidebar_title="Butler",
        sidebar_icon="mdi:robot-happy-outline",
        module_url=f"{STATIC_URL}/ha-butler-panel.js?v={VERSION}",
        require_admin=True,
        config={},
    )
    entry.async_on_unload(entry.add_update_listener(_async_reload))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    # Install and connect ha-mcp by itself, once every integration has loaded.
    if hass.state is CoreState.running:
        entry.async_create_background_task(hass, async_auto_setup(hass), f"{DOMAIN} ha-mcp setup")
    else:

        async def _on_started(_: Event) -> None:
            await async_auto_setup(hass)

        entry.async_on_unload(hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _on_started))
    return True


async def _async_reload(hass: HomeAssistant, entry: ButlerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ButlerConfigEntry) -> bool:
    """Remove the panel."""
    frontend.async_remove_panel(hass, PANEL_URL)
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: ButlerConfigEntry) -> None:
    """Sign out of ChatGPT when the integration is deleted."""
    if entry.data.get(CONF_PROVIDER) == PROVIDER_CHATGPT:
        await ChatGPTAuth(hass, entry.data[CONF_HOST_ID]).async_sign_out()
