"""Decide which tool calls need the user's approval.

Pure functions, no Home Assistant imports, so they can be unit tested alone.

The rule: reading is free, everything that changes Home Assistant waits for
"Approva" in the panel. Plain device commands (turn on a light, set the
thermostat) run straight away and are listed in a summary afterwards, unless
the user asks to confirm them in the options. Locks and alarms are not in
the list, so they always ask.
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
SERVICE_TOOL = "ha_call_service"
BULK_TOOL = "ha_bulk_control"

# Domains whose services operate a device or a helper's state, not configuration.
DEVICE_DOMAINS = frozenset(
    {
        "light", "switch", "fan", "cover", "climate", "media_player", "humidifier",
        "water_heater", "vacuum", "lawn_mower", "valve", "remote", "siren", "scene",
        "input_boolean", "input_number", "input_select", "input_button", "input_text",
        "button", "number", "select", "counter", "timer",
    }
)  # fmt: skip
# Services in those domains that change configuration instead.
CONFIG_SERVICES = frozenset({"reload", "create", "delete", "apply", "set_options"})
# Security devices are never plain device control: they always ask.
SECURITY_DOMAINS = frozenset({"lock", "alarm_control_panel"})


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


def _entity_domains(entity_ids: Any) -> set[str]:
    if isinstance(entity_ids, str):
        entity_ids = entity_ids.split(",")
    if not isinstance(entity_ids, list):
        return set()
    return {str(e).strip().split(".", 1)[0] for e in entity_ids if str(e).strip()}


def is_device_control(tool_name: str, tool_args: dict[str, Any] | None = None) -> bool:
    """True for plain device commands (on/off, brightness, volume...)."""
    args = tool_args or {}
    if tool_name.startswith(DEVICE_CONTROL_PREFIXES):
        domains = args.get("domain")
        domains = [domains] if isinstance(domains, str) else domains if isinstance(domains, list) else []
        return not SECURITY_DOMAINS & set(domains)
    if tool_name == SERVICE_TOOL:
        if args.get("ws_command"):  # raw websocket command: anything goes
            return False
        domain, service = args.get("domain"), args.get("service")
        if domain not in DEVICE_DOMAINS or not isinstance(service, str) or service in CONFIG_SERVICES:
            return False
        data = args.get("data") if isinstance(args.get("data"), dict) else {}
        targets = _entity_domains(args.get("entity_id")) | _entity_domains(data.get("entity_id"))
        return targets <= {domain}
    if tool_name == BULK_TOOL:
        domains: set[str] = set()
        operations = args.get("operations") or []
        if not isinstance(operations, list):
            return False
        for op in operations:
            if not isinstance(op, dict):
                return False
            domains |= _entity_domains([op.get("entity_id", "")])
        selector = args.get("selector")
        if isinstance(selector, dict):
            domains.add(str(selector.get("domain", "")))
        elif selector is not None:
            return False
        return bool(domains) and domains <= DEVICE_DOMAINS
    return False


def needs_approval(
    tool_name: str,
    tool_args: dict[str, Any],
    *,
    read_only_hint: bool | None = None,
    confirm_device_control: bool = False,
) -> bool:
    """Whether this call must wait for the user's approval."""
    name, args = effective_tool(tool_name, tool_args)
    # A hint on the dispatcher says nothing about the tool it dispatches to.
    hint = read_only_hint if name == tool_name else None
    if is_read_only(name, hint):
        return False
    if is_device_control(name, args):
        return confirm_device_control
    return True
