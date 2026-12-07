"""End-to-end tests inside a real Home Assistant test instance."""

from typing import Any
from unittest.mock import patch

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_butler.const import DOMAIN
from custom_components.ha_butler.providers import Provider, StepResult, ToolCall
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

CALLS: list[tuple[str, dict]] = []


class FakeTool(llm.Tool):
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = name
        self.parameters = vol.Schema({vol.Optional("alias"): str})

    async def async_call(self, hass, tool_input, llm_context) -> dict[str, Any]:
        CALLS.append((tool_input.tool_name, tool_input.tool_args))
        return {"ok": True}


class FakeMcpApi(llm.API):
    async def async_get_api_instance(self, llm_context):
        tools = [FakeTool("ha_get_state"), FakeTool("ha_config_set_automation")]
        return llm.APIInstance(self, "fake ha-mcp prompt", llm_context, tools)


class ScriptedProvider(Provider):
    """Reads a state, then proposes an automation, then answers."""

    def add_user(self, text):
        self.history.append(("user", text))

    def add_tool_results(self, results):
        self.history.append(("tools", results))

    async def step(self, system, tools):
        assert {t.name for t in tools} == {"ha_get_state", "ha_config_set_automation"}
        turns = sum(1 for h in self.history if h[0] == "tools")
        if turns == 0:
            return StepResult(text="Controllo.", tool_calls=[ToolCall("1", "ha_get_state", {})])
        if turns == 1:
            return StepResult(tool_calls=[ToolCall("2", "ha_config_set_automation", {"alias": "Luci 23"})])
        return StepResult(text="Fatto.")


@pytest.fixture
async def setup_butler(hass: HomeAssistant):
    CALLS.clear()
    assert await async_setup_component(hass, "conversation", {})
    llm.async_register_api(hass, FakeMcpApi(hass=hass, id="ha_mcp_tools-abc-toolsearch", name="HA-MCP"))
    entry = MockConfigEntry(domain=DOMAIN, data={"provider": "anthropic", "api_key": "k", "model": "claude-opus-5-5"})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ha_butler.async_create_client", return_value=object()),
        patch(
            "custom_components.ha_butler.create_provider",
            side_effect=lambda p, c, m: ScriptedProvider(c, m),
        ),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        yield entry


async def test_config_flow(hass: HomeAssistant) -> None:
    with (
        patch("custom_components.ha_butler.config_flow.async_create_client", return_value=object()),
        patch(
            "custom_components.ha_butler.config_flow.async_list_models",
            return_value=["claude-opus-5-5", "claude-sonnet-5-5"],
        ),
        patch("custom_components.ha_butler.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "anthropic"})
        assert result["step_id"] == "api_key"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "sk-test"})
        assert result["step_id"] == "model"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "claude-opus-5-5"})
    assert result["type"] == "create_entry"
    assert result["data"]["model"] == "claude-opus-5-5"


async def test_config_flow_bad_key(hass: HomeAssistant) -> None:
    with patch("custom_components.ha_butler.config_flow.async_create_client", side_effect=Exception("401")):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "openai"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"api_key": "bad"})
    assert result["errors"] == {"base": "invalid_auth"}


async def _chat_until_approval(client):
    await client.send_json({"id": 1, "type": "ha_butler/chat", "message": "spegni le luci alle 23"})
    assert (await client.receive_json())["success"]
    events = []
    while True:
        ev = (await client.receive_json())["event"]
        events.append(ev)
        if ev["type"] == "approval_request":
            return events


async def test_chat_runs_reads_and_waits_for_approval(hass, hass_ws_client, setup_butler) -> None:
    client = await hass_ws_client(hass)
    events = await _chat_until_approval(client)
    assert [e["type"] for e in events] == ["session", "text", "tool", "approval_request"]
    assert CALLS == [("ha_get_state", {})]  # the write has NOT run yet
    assert events[-1]["tool"] == "ha_config_set_automation"

    await client.send_json(
        {"id": 2, "type": "ha_butler/approve", "request_id": events[-1]["request_id"], "approved": True}
    )
    rest = []
    while not rest or rest[-1].get("type") != "done":
        msg = await client.receive_json()
        if "event" in msg:
            rest.append(msg["event"])
    assert ("ha_config_set_automation", {"alias": "Luci 23"}) in CALLS
    assert [e["type"] for e in rest] == ["approval_result", "tool", "text", "done"]


async def test_rejected_change_never_runs(hass, hass_ws_client, setup_butler) -> None:
    client = await hass_ws_client(hass)
    events = await _chat_until_approval(client)
    await client.send_json(
        {"id": 2, "type": "ha_butler/approve", "request_id": events[-1]["request_id"], "approved": False}
    )
    rest = []
    while not rest or rest[-1].get("type") != "done":
        msg = await client.receive_json()
        if "event" in msg:
            rest.append(msg["event"])
    assert all(name != "ha_config_set_automation" for name, _ in CALLS)
    assert rest[0] == {"type": "approval_result", "request_id": events[-1]["request_id"], "approved": False}


async def test_chat_survives_leaving_the_panel(hass, hass_ws_client, setup_butler) -> None:
    """Closing the panel stops the updates, not the conversation."""
    client = await hass_ws_client(hass)
    events = await _chat_until_approval(client)
    session_id = events[0]["session_id"]
    request_id = events[-1]["request_id"]
    # The panel goes away (page change): unsubscribe.
    await client.send_json({"id": 2, "type": "unsubscribe_events", "subscription": 1})
    assert (await client.receive_json())["success"]

    # Coming back: the panel gets the whole conversation and keeps following it.
    other = await hass_ws_client(hass)
    await other.send_json({"id": 1, "type": "ha_butler/session", "session_id": session_id})
    assert (await other.receive_json())["success"]
    snapshot = (await other.receive_json())["event"]
    assert snapshot["type"] == "snapshot"
    assert snapshot["busy"] is True
    assert [e["type"] for e in snapshot["transcript"]] == ["user", "text", "tool", "approval_request"]
    assert snapshot["transcript"][0]["text"] == "spegni le luci alle 23"

    await other.send_json({"id": 2, "type": "ha_butler/approve", "request_id": request_id, "approved": True})
    rest = []
    while not rest or rest[-1].get("type") != "done":
        msg = await other.receive_json()
        if "event" in msg:
            rest.append(msg["event"])
    assert ("ha_config_set_automation", {"alias": "Luci 23"}) in CALLS
    assert [e["type"] for e in rest] == ["approval_result", "tool", "text", "done"]

    # Later the finished conversation is still there.
    await other.send_json({"id": 3, "type": "ha_butler/session", "session_id": session_id})
    assert (await other.receive_json())["success"]
    snapshot = (await other.receive_json())["event"]
    assert snapshot["busy"] is False
    assert snapshot["transcript"][-1]["type"] == "text"
    assert (await other.receive_json())["event"]["type"] == "done"

    await other.send_json({"id": 4, "type": "ha_butler/session", "session_id": "missing"})
    assert (await other.receive_json())["error"]["code"] == "not_found"
