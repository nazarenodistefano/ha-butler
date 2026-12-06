"""HA Butler: an AI assistant inside Home Assistant."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv

from .agent import ApprovalRegistry, ButlerSession
from .const import (
    CONF_API_KEY,
    CONF_CONFIRM_DEVICE_CONTROL,
    CONF_MODEL,
    CONF_PROVIDER,
    DEFAULT_MODELS,
    DOMAIN,
    PANEL_COMPONENT,
    PANEL_URL,
    STATIC_URL,
    VERSION,
)
from .providers import async_create_client, create_provider
from .websocket_api import async_register_websocket_commands

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

type ButlerConfigEntry = ConfigEntry[ButlerData]


@dataclass
class ButlerData:
    """Runtime state of the integration."""

    client: object
    provider: str
    model: str
    confirm_device_control: bool
    approvals: ApprovalRegistry = field(default_factory=ApprovalRegistry)
    sessions: dict[str, ButlerSession] = field(default_factory=dict)

    def new_session(self, hass: HomeAssistant, user_id: str | None) -> ButlerSession:
        session = ButlerSession(
            hass,
            create_provider(self.provider, self.client, self.model),
            self.approvals,
            user_id=user_id,
            confirm_device_control=self.confirm_device_control,
        )
        self.sessions[session.id] = session
        return session


async def async_setup(hass: HomeAssistant, config: dict) -> bool:
    """Register the websocket commands and panel files once."""
    async_register_websocket_commands(hass)
    await hass.http.async_register_static_paths(
        [StaticPathConfig(STATIC_URL, str(Path(__file__).parent / "frontend"), cache_headers=False)]
    )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ButlerConfigEntry) -> bool:
    """Set up from a config entry."""
    provider = entry.data[CONF_PROVIDER]
    client = await async_create_client(hass, provider, entry.data[CONF_API_KEY])
    entry.runtime_data = ButlerData(
        client=client,
        provider=provider,
        model=entry.options.get(CONF_MODEL) or entry.data.get(CONF_MODEL) or DEFAULT_MODELS[provider],
        confirm_device_control=entry.options.get(CONF_CONFIRM_DEVICE_CONTROL, False),
    )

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
    return True


async def _async_reload(hass: HomeAssistant, entry: ButlerConfigEntry) -> None:
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ButlerConfigEntry) -> bool:
    """Remove the panel."""
    frontend.async_remove_panel(hass, PANEL_URL)
    return True
