"""Settings > Updates entry for a copy of HA Butler installed by the add-on."""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from homeassistant.components.update import UpdateEntity, UpdateEntityFeature
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback

from .const import DOMAIN, REPOSITORY_URL, VERSION
from .self_update import UpdateError, async_install_release, async_latest_release, installed_by_addon

SCAN_INTERVAL = timedelta(hours=6)


async def async_setup_entry(hass: HomeAssistant, entry, async_add_entities: AddEntitiesCallback) -> None:
    # HACS already offers updates for the copies it installed.
    if await hass.async_add_executor_job(installed_by_addon):
        async_add_entities([ButlerUpdate(entry.entry_id)], update_before_add=True)


class ButlerUpdate(UpdateEntity):
    """New HA Butler releases from GitHub."""

    _attr_has_entity_name = True
    _attr_translation_key = "ha_butler"
    _attr_title = "HA Butler"
    _attr_release_url = f"{REPOSITORY_URL}/releases"
    _attr_supported_features = UpdateEntityFeature.INSTALL | UpdateEntityFeature.RELEASE_NOTES
    _attr_installed_version = VERSION

    def __init__(self, entry_id: str) -> None:
        self._attr_unique_id = f"{entry_id}_update"
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry_id)},
            name="HA Butler",
            manufacturer="HA Butler",
            entry_type=DeviceEntryType.SERVICE,
            sw_version=VERSION,
        )
        self._release: dict[str, Any] | None = None

    async def async_update(self) -> None:
        try:
            self._release = await async_latest_release(self.hass)
        except (UpdateError, Exception):  # noqa: BLE001 - offline: keep the last answer
            return
        self._attr_latest_version = self._release["version"]
        self._attr_release_url = self._release.get("url") or self._attr_release_url

    async def async_release_notes(self) -> str | None:
        return self._release["notes"] if self._release else None

    async def async_install(self, version: str | None, backup: bool, **kwargs: Any) -> None:
        if self._release is None:
            await self.async_update()
        if self._release is None:
            raise HomeAssistantError("Non riesco a leggere l'ultima versione da GitHub")
        try:
            await async_install_release(self.hass, self._release)
        except UpdateError as err:
            raise HomeAssistantError(str(err)) from err
        # The new code runs after the restart; until then show it as installed.
        self._attr_installed_version = self._release["version"]
        self.async_write_ha_state()
