"""Repair that restarts Home Assistant after an update of HA Butler."""

from __future__ import annotations

from homeassistant.components.repairs import ConfirmRepairFlow, RepairsFlow
from homeassistant.core import HomeAssistant

from .self_update import RESTART_ISSUE


class RestartFlow(ConfirmRepairFlow):
    """Confirm, then restart."""

    async def async_step_confirm(self, user_input=None):
        if user_input is not None:
            await self.hass.services.async_call("homeassistant", "restart", blocking=False)
        return await super().async_step_confirm(user_input)


async def async_create_fix_flow(hass: HomeAssistant, issue_id: str, data) -> RepairsFlow:
    if issue_id == RESTART_ISSUE:
        return RestartFlow()
    raise ValueError(issue_id)
