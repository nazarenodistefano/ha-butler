"""Subscriptions (Claude Code add-on, ChatGPT plan) and local models."""

import asyncio
import time
from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import parse_qs, urlparse

import probatio as vol
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_butler import chatgpt
from custom_components.ha_butler.const import DOMAIN, MCP_PATH
from custom_components.ha_butler.providers import ProviderError, ToolSpec
from homeassistant import config_entries
from homeassistant.core import HomeAssistant
from homeassistant.helpers import llm
from homeassistant.helpers.service_info.hassio import HassioServiceInfo
from homeassistant.setup import async_setup_component

CALLS: list[str] = []


class FakeTool(llm.Tool):
    def __init__(self, name: str) -> None:
        self.name = name
        self.description = name
        self.parameters = vol.Schema({vol.Optional("alias"): str})

    async def async_call(self, hass, tool_input, llm_context):
        CALLS.append(tool_input.tool_name)
        return {"ok": True}


class FakeMcpApi(llm.API):
    async def async_get_api_instance(self, llm_context):
        return llm.APIInstance(
            self, "prompt", llm_context, [FakeTool("ha_get_state"), FakeTool("ha_config_set_automation")]
        )


# Local models


async def test_local_flow(hass: HomeAssistant) -> None:
    with (
        patch("custom_components.ha_butler.config_flow.async_create_client", return_value=object()) as create,
        patch("custom_components.ha_butler.config_flow.async_list_models", return_value=["qwen3:8b", "llama3.2"]),
        patch("custom_components.ha_butler.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "local"})
        assert result["step_id"] == "local"
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"base_url": "http://192.168.1.10:11434/v1"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "qwen3:8b"})
    assert result["type"] == "create_entry"
    assert result["data"] == {"provider": "local", "base_url": "http://192.168.1.10:11434/v1", "model": "qwen3:8b"}
    assert create.call_args.args[1:] == ("local", None, "http://192.168.1.10:11434/v1")


async def test_local_flow_unreachable(hass: HomeAssistant) -> None:
    with patch("custom_components.ha_butler.config_flow.async_create_client", side_effect=OSError):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "local"})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"base_url": "http://nope:1/v1"})
    assert result["errors"] == {"base": "cannot_connect"}


# ChatGPT plan


def test_authorize_url_follows_openai_guide() -> None:
    url = chatgpt.build_authorize_url(host_id="urn:uuid:x", state="s", nonce="n", challenge="c")
    query = {k: v[0] for k, v in parse_qs(urlparse(url).query).items()}
    assert url.startswith("https://auth.openai.com/api/accounts/authorize?")
    assert query["client_id"] == "dynamic_agent_client"
    assert query["agent_name_hint"] == "HA Butler"
    assert query["redirect_uri"] == "http://127.0.0.1:1455/auth/callback"
    assert "chatgpt.tokens.use.direct" in query["scope"].split()
    assert query["resource"] == "https://api.openai.com/v1"
    assert query["code_challenge_method"] == "S256"
    again = chatgpt.build_authorize_url(host_id="urn:uuid:x", state="s", nonce="n", challenge="c", client_id="oaiapp_1")
    assert "agent_name_hint" not in again and "client_id=oaiapp_1" in again


def test_parse_callback() -> None:
    ok = "http://127.0.0.1:1455/auth/callback?code=abc&state=s1&client_id=oaiapp_9"
    assert chatgpt.parse_callback(ok, "s1") == ("abc", "oaiapp_9")
    for url, state, error in [
        (ok, "other", "bad_state"),
        ("http://127.0.0.1:1455/auth/callback?error=access_denied&state=s1", "s1", "access_denied"),
        ("http://127.0.0.1:1455/auth/callback?code=abc&state=s1", "s1", "bad_callback"),
        ("http://127.0.0.1:1455/auth/callback?code=a&state=s1&client_id=dynamic_agent_client", "s1", "bad_callback"),
    ]:
        with pytest.raises(chatgpt.ChatGPTAuthError, match=error):
            chatgpt.parse_callback(url, state)


async def test_chatgpt_flow(hass: HomeAssistant) -> None:
    record = {"host_id": "urn:uuid:h", "client_id": "oaiapp_1", "email": "a@b.c", "access_token": "t"}
    with (
        patch("custom_components.ha_butler.config_flow.async_finish_sign_in", return_value=record) as finish,
        patch("custom_components.ha_butler.config_flow.async_list_plan_models", return_value=["gpt-6.2-sol"]),
        patch("custom_components.ha_butler.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "chatgpt"})
        assert result["step_id"] == "chatgpt"
        assert result["description_placeholders"]["auth_url"].startswith("https://auth.openai.com/")
        result = await hass.config_entries.flow.async_configure(
            result["flow_id"], {"callback_url": "http://127.0.0.1:1455/auth/callback?code=x"}
        )
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": "gpt-6.2-sol"})
    assert result["data"] == {
        "provider": "chatgpt",
        "host_id": "urn:uuid:h",
        "client_id": "oaiapp_1",
        "account": "a@b.c",
        "model": "gpt-6.2-sol",
    }
    assert "verifier" in finish.call_args.kwargs


async def test_chatgpt_refresh_rotates_tokens(hass: HomeAssistant, aioclient_mock) -> None:
    store = chatgpt._store(hass, "urn:uuid:h")
    await store.async_save(
        {
            "client_id": "oaiapp_1",
            "access_token": "old",
            "refresh_token": "r1",
            "expires_at": time.time() + 10,
            "scope": "s",
        }
    )
    aioclient_mock.post(chatgpt.TOKEN_URL, json={"access_token": "new", "refresh_token": "r2", "expires_in": 3600})
    auth = chatgpt.ChatGPTAuth(hass, "urn:uuid:h")
    assert await auth.async_access_token() == "new"
    sent = aioclient_mock.mock_calls[0][2]
    assert sent == {
        "grant_type": "refresh_token",
        "client_id": "oaiapp_1",
        "refresh_token": "r1",
        "resource": "https://api.openai.com/v1",
    }
    saved = await store.async_load()
    assert saved["refresh_token"] == "r2" and saved["access_token"] == "new"
    # Still fresh: no second call.
    assert await auth.async_access_token() == "new"
    assert aioclient_mock.call_count == 1


class FakeStream:
    def __init__(self, events):
        self.events = events

    def __aiter__(self):
        async def gen():
            for event in self.events:
                yield event

        return gen()


async def test_chatgpt_provider_uses_responses_api(hass: HomeAssistant) -> None:
    from openai.types.responses import Response

    response = Response.model_validate(
        {
            "id": "resp_1",
            "object": "response",
            "created_at": 0,
            "model": "gpt-6.2-sol",
            "status": "completed",
            "parallel_tool_calls": True,
            "tool_choice": "auto",
            "tools": [],
            "output": [
                {"type": "reasoning", "id": "rs_1", "summary": []},
                {
                    "type": "function_call",
                    "id": "fc_1",
                    "call_id": "call_1",
                    "name": "ha_get_state",
                    "arguments": '{"entity_id": "sensor.t"}',
                    "status": "completed",
                },
            ],
        }
    )
    captured = {}

    async def create(**kwargs):
        captured.update(kwargs)
        return FakeStream([SimpleNamespace(type="response.completed", response=response)])

    auth = SimpleNamespace(async_access_token=lambda: asyncio.sleep(0, "tok"))
    provider = chatgpt.ChatGPTProvider(hass, auth, "gpt-6.2-sol")
    provider.client = SimpleNamespace(responses=SimpleNamespace(create=create))
    provider._client_token = "tok"
    provider.add_user("che temperatura c'è?")
    result = await provider.step("istruzioni", [ToolSpec("ha_get_state", "read", {"type": "object"})])

    assert captured["store"] is False and captured["stream"] is True
    assert captured["instructions"] == "istruzioni"
    assert captured["tools"][0] == {
        "type": "function",
        "name": "ha_get_state",
        "description": "read",
        "parameters": {"type": "object"},
        "strict": False,
    }
    assert [(c.id, c.args) for c in result.tool_calls] == [("call_1", {"entity_id": "sensor.t"})]
    # Reasoning items and server ids are not sent back with store=false.
    assert [item.get("type", "message") for item in provider.history] == ["message", "function_call"]
    assert "id" not in provider.history[1]


async def test_chatgpt_usage_limit_message(hass: HomeAssistant) -> None:
    failed = SimpleNamespace(error={"code": "subscription_sharing_usage_limit_exceeded"})

    async def create(**kwargs):
        return FakeStream([SimpleNamespace(type="response.failed", response=failed)])

    provider = chatgpt.ChatGPTProvider(hass, SimpleNamespace(async_access_token=lambda: asyncio.sleep(0, "t")), "m")
    provider.client = SimpleNamespace(responses=SimpleNamespace(create=create))
    provider._client_token = "t"
    provider.add_user("ciao")
    with pytest.raises(ProviderError, match="limite di utilizzo del tuo piano ChatGPT"):
        await provider.step("s", [])


# Claude subscription through the add-on


async def test_hassio_discovery_signs_in_to_claude_without_a_terminal(hass: HomeAssistant) -> None:
    info = HassioServiceInfo(
        config={"host": "abc-ha-butler-claude-code", "port": 8099, "token": "tok"},
        name="HA Butler Claude Code",
        slug="ha_butler_claude_code",
        uuid="1",
    )
    cf = "custom_components.ha_butler.config_flow"
    link = "https://claude.ai/oauth/authorize?state=1"
    with (
        patch(f"{cf}.async_check_bridge", return_value={"logged_in": False}),
        patch(f"{cf}.async_login_start", return_value=link) as start,
        patch(f"{cf}.async_login_code", side_effect=[False, True]) as code,
        patch("custom_components.ha_butler.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "hassio"}, data=info)
        assert result["step_id"] == "claude_login"
        assert result["description_placeholders"]["login_url"] == link
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "wrong"})
        assert result["errors"] == {"base": "claude_login_failed"}
        assert start.call_count == 2  # a fresh link after a failed code
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"code": "right"})
        assert code.call_args.args[1:] == ("http://abc-ha-butler-claude-code:8099", "tok", "right")
        assert result["step_id"] == "model"
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"model": ""})
    assert result["data"]["provider"] == "claude_code"
    assert result["data"]["bridge_url"] == "http://abc-ha-butler-claude-code:8099"
    assert result["data"]["bridge_token"] == "tok"
    assert "code" not in result["data"]


async def test_hassio_discovery_already_signed_in_goes_to_model(hass: HomeAssistant) -> None:
    info = HassioServiceInfo(config={"host": "h", "port": 8099, "token": "tok"}, name="x", slug="x", uuid="1")
    with patch("custom_components.ha_butler.config_flow.async_check_bridge", return_value={"logged_in": True}):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": "hassio"}, data=info)
    assert result["step_id"] == "model"


@pytest.mark.parametrize(
    ("supervisor", "reason"),
    [(True, "claude_code_addon_needed"), (False, "claude_code_needs_supervisor")],
)
async def test_claude_code_by_hand_explains_the_addon(hass: HomeAssistant, supervisor: bool, reason: str) -> None:
    """Choosing the Claude subscription without the add-on explains what to do instead of empty fields."""
    with patch("custom_components.ha_butler.config_flow.is_hassio", return_value=supervisor):
        result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "claude_code"})
    assert result["type"] == "abort"
    assert result["reason"] == reason
    if supervisor:
        assert "supervisor_addon" in result["description_placeholders"]["repository_link"]


async def test_claude_code_by_hand_points_to_the_discovered_addon(hass: HomeAssistant) -> None:
    info = HassioServiceInfo(config={"host": "h", "port": 8099, "token": "tok"}, name="x", slug="x", uuid="1")
    cf = "custom_components.ha_butler.config_flow"
    with (
        patch(f"{cf}.async_check_bridge", return_value={"logged_in": False}),
        patch(f"{cf}.async_login_start", return_value="https://claude.ai/oauth/authorize"),
    ):
        await hass.config_entries.flow.async_init(DOMAIN, context={"source": "hassio"}, data=info)
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    result = await hass.config_entries.flow.async_configure(result["flow_id"], {"provider": "claude_code"})
    assert result["reason"] == "claude_code_discovered"


async def test_claude_code_tools_go_through_mcp_with_approval(hass, hass_client_no_auth, hass_ws_client) -> None:
    """Claude Code's tool calls reach HA through /api/ha_butler/mcp and wait for Approva."""
    CALLS.clear()
    assert await async_setup_component(hass, "conversation", {})
    llm.async_register_api(hass, FakeMcpApi(hass=hass, id="ha_mcp_tools-x-toolsearch", name="HA-MCP"))
    seen: dict = {}

    class FakeClaudeCode:
        """Plays Claude Code: lists tools and calls them over MCP."""

        runs_own_loop = True

        async def async_run(self, session, text, system, emit):
            secret = hass.config_entries.async_loaded_entries(DOMAIN)[0].runtime_data.mcp_secret
            headers = {"Authorization": f"Bearer {secret}", "X-Butler-Session": session.id}

            async def rpc(method, params=None, rid=1):
                resp = await http.post(
                    MCP_PATH,
                    json={"jsonrpc": "2.0", "id": rid, "method": method, "params": params or {}},
                    headers=headers,
                )
                return await resp.json()

            seen["denied"] = (await http.post(MCP_PATH, json={"jsonrpc": "2.0", "id": 1, "method": "ping"})).status
            seen["init"] = await rpc("initialize", {"protocolVersion": "2025-06-18"})
            seen["tools"] = await rpc("tools/list")
            seen["read"] = await rpc("tools/call", {"name": "ha_get_state", "arguments": {}})
            seen["write"] = await rpc("tools/call", {"name": "ha_config_set_automation", "arguments": {"alias": "x"}})
            emit({"type": "text", "text": "fatto"})

    entry = MockConfigEntry(
        domain=DOMAIN, data={"provider": "claude_code", "bridge_url": "http://b:8099", "bridge_token": "t", "model": ""}
    )
    entry.add_to_hass(hass)
    with patch("custom_components.ha_butler.ClaudeCodeProvider", return_value=FakeClaudeCode()):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        # Start the HTTP test server only after every component registered its views.
        http = await hass_client_no_auth()

        ws = await hass_ws_client(hass)
        await ws.send_json({"id": 1, "type": "ha_butler/chat", "message": "crea un'automazione"})
        assert (await ws.receive_json())["success"]
        events = []
        while True:
            msg = await ws.receive_json()
            if msg["type"] == "result":  # the reply to ha_butler/approve
                assert msg["success"]
                continue
            event = msg["event"]
            events.append(event)
            if event["type"] == "approval_request":
                assert CALLS == ["ha_get_state"]  # the write waits
                await ws.send_json(
                    {"id": 2, "type": "ha_butler/approve", "request_id": event["request_id"], "approved": True}
                )
            if event["type"] == "done":
                break

        assert seen["denied"] == 401
        assert seen["init"]["result"]["serverInfo"]["name"] == "ha-butler"
        assert {t["name"] for t in seen["tools"]["result"]["tools"]} == {"ha_get_state", "ha_config_set_automation"}
        assert seen["read"]["result"]["isError"] is False
        assert seen["write"]["result"]["isError"] is False
        assert CALLS == ["ha_get_state", "ha_config_set_automation"]
        assert [e["type"] for e in events if e["type"] != "success"][-2:] == ["text", "done"]
