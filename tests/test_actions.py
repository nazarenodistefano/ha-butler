"""Device commands run without a prompt and show up in the summary."""

from custom_components.ha_butler.actions import describe
from custom_components.ha_butler.agent import ApprovalRegistry, ButlerSession


class FakeToolbox:
    def __init__(self, error: bool = False) -> None:
        self.calls = []
        self.error = error

    def read_only_hint(self, name):
        return None

    async def call(self, name, args):
        self.calls.append((name, args))
        return '{"ok": true}', self.error


def session(hass):
    return ButlerSession(hass, None, ApprovalRegistry(), user_id=None, confirm_device_control=False)


async def test_light_command_runs_and_is_summarised(hass) -> None:
    hass.states.async_set("light.cucina", "off", {"friendly_name": "Luce cucina"})
    events, toolbox = [], FakeToolbox()
    args = {"domain": "light", "service": "turn_off", "entity_id": "light.cucina"}
    await session(hass)._call(
        toolbox, "1", "ha_call_tool", {"name": "ha_call_service", "arguments": args}, events.append
    )
    assert toolbox.calls  # ran straight away
    assert [e["type"] for e in events] == ["tool", "action"]
    assert events[-1] == {"type": "action", "text": "Spegnimento · Luce cucina", "ok": True}


async def test_failed_command_is_marked(hass) -> None:
    events = []
    args = {"domain": "climate", "service": "set_temperature", "entity_id": "climate.casa", "data": {"temperature": 21}}
    await session(hass)._call(FakeToolbox(error=True), "1", "ha_call_service", args, events.append)
    assert events[-1] == {"type": "action", "text": "Temperatura 21° · climate.casa", "ok": False}


async def test_reads_are_not_in_the_summary(hass) -> None:
    events = []
    await session(hass)._call(FakeToolbox(), "1", "ha_get_state", {}, events.append)
    assert [e["type"] for e in events] == ["tool"]


def test_descriptions(hass) -> None:
    hass.states.async_set("switch.presa", "on", {"friendly_name": "Presa"})
    bulk = {
        "operations": [
            {"entity_id": "switch.presa", "action": "off"},
            {"entity_id": "light.x", "action": "on", "parameters": {"brightness_pct": 40}},
        ]
    }
    assert describe(hass, "ha_bulk_control", bulk) == ["Spegnimento · Presa", "Accensione al 40% · light.x"]
    sel = {"selector": {"domain": "light", "area_ids": ["cucina"]}, "action": "off"}
    assert describe(hass, "ha_bulk_control", sel) == ["Spegnimento · light in cucina"]
    assert describe(hass, "HassTurnOn", {"name": "lampada", "area": "salotto"}) == ["Accensione · lampada salotto"]
