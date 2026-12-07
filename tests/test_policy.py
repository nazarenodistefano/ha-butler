"""Tests for the approval policy (no Home Assistant needed)."""

import importlib.util
from pathlib import Path

_spec = importlib.util.spec_from_file_location(
    "policy", Path(__file__).parents[1] / "custom_components/ha_butler/policy.py"
)
policy = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(policy)


def test_reads_are_free():
    assert not policy.needs_approval("ha_get_state", {"entity_id": "light.x"})
    assert not policy.needs_approval("ha_config_get_automation", {})
    assert not policy.needs_approval("ha_search_tools", {"query": "dashboard"})
    assert not policy.needs_approval("GetLiveContext", {})


def test_config_changes_need_approval():
    assert policy.needs_approval("ha_config_set_automation", {"config": {}})
    assert policy.needs_approval("ha_config_set_dashboard", {})
    assert policy.needs_approval("ha_set_integration", {})
    assert policy.needs_approval("ha_call_service", {"domain": "homeassistant", "service": "restart"})


def test_dispatcher_is_unwrapped():
    read = {"name": "ha_get_history", "arguments": {"entity_id": "sensor.t"}}
    write = {"name": "ha_config_remove_automation", "arguments": {"id": "a"}}
    assert not policy.needs_approval("ha_call_tool", read)
    assert policy.needs_approval("ha_call_tool", write)
    assert policy.effective_tool("ha_call_tool", write) == ("ha_config_remove_automation", {"id": "a"})


def test_dispatcher_hint_does_not_leak():
    write = {"name": "ha_config_remove_automation", "arguments": {}}
    assert policy.needs_approval("ha_call_tool", write, read_only_hint=True)


def test_device_control_follows_option():
    assert not policy.needs_approval("HassTurnOn", {"name": "luce"})
    assert policy.needs_approval("HassTurnOn", {"name": "luce"}, confirm_device_control=True)


def test_unknown_tools_need_approval():
    assert policy.needs_approval("something_new", {})
    assert not policy.needs_approval("something_new", {}, read_only_hint=True)


def test_device_commands_run_without_asking():
    assert not policy.needs_approval(
        "ha_call_service", {"domain": "light", "service": "turn_on", "entity_id": "light.salotto"}
    )
    assert not policy.needs_approval(
        "ha_call_service",
        {"domain": "climate", "service": "set_temperature", "entity_id": "climate.casa", "data": {"temperature": 21}},
    )
    wrapped = {
        "name": "ha_call_service",
        "arguments": {"domain": "cover", "service": "close_cover", "entity_id": "cover.a,cover.b"},
    }
    assert not policy.needs_approval("ha_call_tool", wrapped)
    bulk = {"operations": [{"entity_id": "light.a", "action": "off"}, {"entity_id": "switch.b", "action": "on"}]}
    assert not policy.needs_approval("ha_bulk_control", bulk)
    assert not policy.needs_approval(
        "ha_bulk_control", {"selector": {"domain": "light", "area_ids": ["cucina"]}, "action": "off"}
    )
    # The option still turns the prompt back on.
    assert policy.needs_approval(
        "ha_call_service",
        {"domain": "light", "service": "turn_on", "entity_id": "light.x"},
        confirm_device_control=True,
    )


def test_anything_beyond_device_commands_still_asks():
    ask = policy.needs_approval
    assert ask("ha_call_service", {"domain": "lock", "service": "unlock", "entity_id": "lock.porta"})
    assert ask("ha_call_service", {"domain": "alarm_control_panel", "service": "alarm_disarm"})
    assert ask("ha_call_service", {"domain": "scene", "service": "create", "data": {"scene_id": "x"}})
    assert ask("ha_call_service", {"domain": "input_select", "service": "set_options"})
    assert ask("ha_call_service", {"domain": "automation", "service": "turn_off", "entity_id": "automation.a"})
    assert ask("ha_call_service", {"domain": "script", "service": "turn_on", "entity_id": "script.a"})
    assert ask("ha_call_service", {"domain": "light", "service": "turn_on", "entity_id": "lock.porta"})
    assert ask("ha_call_service", {"domain": "light", "service": "turn_on", "data": {"entity_id": ["lock.porta"]}})
    assert ask("ha_call_service", {"domain": "light", "service": "turn_on", "ws_command": "config/auth/delete"})
    assert ask("ha_bulk_control", {"operations": [{"entity_id": "lock.porta", "action": "off"}]})
    assert ask("ha_bulk_control", {"selector": {"domain": "lock"}, "action": "off"})
    assert ask("ha_bulk_control", {})
    assert ask("HassTurnOff", {"name": "porta", "domain": ["lock"]})
