"""Decide which tool calls need the user's approval.

Pure functions, no Home Assistant imports, so they can be unit tested alone.

The rule: reading is free, everything that changes Home Assistant waits for
"Approva" in the panel. Simple device commands (turn on a light) can skip the
prompt when the user allows it in the options.
"""

from __future__ import annotations

from typing import Any

# ha-mcp's tool-search mode routes every call through this dispatcher.
DISPATCH_TOOL = "ha_call_tool"
SEARCH_TOOL = "ha_search_tools"

READ_ONLY_PREFIXES = (
    "ha_get_",
    "ha_list_",
    "ha_search",
    "ha_config_get_",
    "ha_config_list_",
    "ha_eval_template",
    "ha_read_file",
    # Home Assistant's built-in Assist API
    "Get",
)

# Built-in Assist intents that only operate devices, never configuration.
DEVICE_CONTROL_PREFIXES = ("Hass",)
DEVICE_CONTROL_TOOLS = ("ha_bulk_control",)


def effective_tool(tool_name: str, tool_args: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Return the tool that will really run, unwrapping ha-mcp's dispatcher."""
    if tool_name == DISPATCH_TOOL:
        inner = tool_args.get("name")
        inner_args = tool_args.get("arguments")
        if isinstance(inner, str):
            return inner, inner_args if isinstance(inner_args, dict) else {}
    return tool_name, tool_args


def is_read_only(tool_name: str, read_only_hint: bool | None = None) -> bool:
    """True when the tool only reads."""
    if tool_name == SEARCH_TOOL:
        return True
    if tool_name.startswith(READ_ONLY_PREFIXES):
        return True
    return bool(read_only_hint)


def is_device_control(tool_name: str) -> bool:
    """True for plain device commands (on/off, brightness, volume...)."""
    return tool_name.startswith(DEVICE_CONTROL_PREFIXES) or tool_name in DEVICE_CONTROL_TOOLS


def needs_approval(
    tool_name: str,
    tool_args: dict[str, Any],
    *,
    read_only_hint: bool | None = None,
    confirm_device_control: bool = False,
) -> bool:
    """Whether this call must wait for the user's approval."""
    name, _ = effective_tool(tool_name, tool_args)
    # A hint on the dispatcher says nothing about the tool it dispatches to.
    hint = read_only_hint if name == tool_name else None
    if is_read_only(name, hint):
        return False
    if is_device_control(name):
        return confirm_device_control
    return True
