"""Bridge to the tools ha-mcp registers as a Home Assistant LLM API.

ha-mcp (homeassistant-ai/ha-mcp) exposes its ~87 tools through Home
Assistant's own LLM API registry, so we use them without speaking MCP
ourselves. If ha-mcp is not installed we fall back to Home Assistant's
built-in Assist API, which can only operate devices.
"""

from __future__ import annotations

import dataclasses
import json
import logging
from typing import Any

import probatio

from homeassistant.core import Context, HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm

from .const import ASSIST_API_ID, DOMAIN, HA_MCP_API_PREFIX, HA_MCP_TOOLSEARCH_SUFFIX
from .providers import ToolSpec

_LOGGER = logging.getLogger(__name__)

MAX_RESULT_CHARS = 60_000


def pick_api_id(api_ids: list[str]) -> str | None:
    """Prefer ha-mcp in tool-search mode (small context), then full ha-mcp, then Assist."""
    mcp = [i for i in api_ids if i.startswith(HA_MCP_API_PREFIX)]
    for api_id in mcp:
        if api_id.endswith(HA_MCP_TOOLSEARCH_SUFFIX):
            return api_id
    if mcp:
        return mcp[0]
    if ASSIST_API_ID in api_ids:
        return ASSIST_API_ID
    return None


def _llm_context(hass: HomeAssistant, user_id: str | None) -> llm.LLMContext:
    """Build an LLMContext with whatever fields this Home Assistant version has."""
    values = {
        "platform": DOMAIN,
        "context": Context(user_id=user_id),
        "language": hass.config.language,
        "assistant": None,
        "device_id": None,
    }
    names = {f.name for f in dataclasses.fields(llm.LLMContext)}
    return llm.LLMContext(**{k: v for k, v in values.items() if k in names})


@dataclasses.dataclass
class Toolbox:
    """The tools of one conversation."""

    api: llm.APIInstance
    using_ha_mcp: bool

    @property
    def prompt(self) -> str:
        return self.api.api_prompt

    def specs(self) -> list[ToolSpec]:
        specs = []
        for tool in self.api.tools:
            try:
                schema = probatio.to_openapi(
                    tool.parameters, custom_serializer=self.api.custom_serializer, openapi_version="3.1.0"
                )
            except Exception:  # noqa: BLE001 - one bad schema must not break the chat
                _LOGGER.warning("Skipping tool %s: schema not convertible", tool.name)
                continue
            specs.append(ToolSpec(tool.name, tool.description or "", schema))
        return specs

    def read_only_hint(self, tool_name: str) -> bool | None:
        for tool in self.api.tools:
            if tool.name == tool_name:
                annotations = getattr(tool, "annotations", None)
                return getattr(annotations, "read_only", None)
        return None

    async def call(self, tool_name: str, tool_args: dict[str, Any]) -> tuple[str, bool]:
        """Run a tool; return (JSON text for the model, is_error)."""
        try:
            result = await self.api.async_call_tool(llm.ToolInput(tool_name=tool_name, tool_args=tool_args))
            is_error = bool(getattr(result, "error", False)) or (
                isinstance(result, dict) and "error" in result and len(result) == 1
            )
            data = getattr(result, "data", result)
        except HomeAssistantError as err:
            data, is_error = {"error": str(err)}, True
        except Exception as err:  # noqa: BLE001 - report to the model, keep chatting
            _LOGGER.exception("Tool %s failed", tool_name)
            data, is_error = {"error": f"{type(err).__name__}: {err}"}, True
        text = json.dumps(data, default=str, ensure_ascii=False)
        if len(text) > MAX_RESULT_CHARS:
            text = text[:MAX_RESULT_CHARS] + "... [risultato troncato]"
        return text, is_error


async def async_get_toolbox(hass: HomeAssistant, user_id: str | None) -> Toolbox:
    """Find the best available LLM API and open it for one conversation."""
    api_id = pick_api_id([api.id for api in llm.async_get_apis(hass)])
    if api_id is None:
        raise HomeAssistantError("Nessuna API di strumenti disponibile in Home Assistant")
    instance = await llm.async_get_api(hass, api_id, _llm_context(hass, user_id))
    return Toolbox(instance, using_ha_mcp=api_id.startswith(HA_MCP_API_PREFIX))
