"""The add-on bridge, with a fake claude CLI."""

import importlib.util
import json
from pathlib import Path
import sys

import pytest

ADDON = Path(__file__).parents[1]
sys.path.insert(0, str(ADDON))  # bridge.py imports installer.py from its own folder
FAKE = ADDON / "tests/fixtures/fake_claude.py"


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.setenv("BUTLER_DATA", str(tmp_path))
    monkeypatch.setenv("CLAUDE_BIN", str(FAKE))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(tmp_path / "calls.log"))
    spec = importlib.util.spec_from_file_location("bridge", ADDON / "bridge.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def calls(tmp_path):
    return [json.loads(line) for line in (tmp_path / "calls.log").read_text().splitlines()]


BODY = {
    "message": "accendi la luce",
    "system": "sei Butler",
    "session_id": "6f1c1f9e-2c5e-4a55-9a52-0d1f1d1f1d1f",
    "resume": False,
    "mcp": {"path": "/api/ha_butler/mcp", "token": "secret", "butler_session": "abc"},
}


def test_command_has_no_builtin_tools_and_only_butler_mcp(bridge) -> None:
    cmd = bridge.build_command(BODY, {"ha_url": "http://homeassistant:8123", "model": "sonnet"})
    assert cmd[cmd.index("--tools") + 1] == ""
    assert cmd[cmd.index("--allowedTools") + 1] == "mcp__butler"
    assert "--strict-mcp-config" in cmd
    assert cmd[cmd.index("--permission-mode") + 1] == "dontAsk"
    assert cmd[cmd.index("--session-id") + 1] == BODY["session_id"]
    assert cmd[cmd.index("--model") + 1] == "sonnet"
    server = json.loads(cmd[cmd.index("--mcp-config") + 1])["mcpServers"]["butler"]
    assert server["url"] == "http://homeassistant:8123/api/ha_butler/mcp"
    assert server["headers"] == {"Authorization": "Bearer secret", "X-Butler-Session": "abc"}

    resumed = bridge.build_command({**BODY, "resume": True}, {})
    assert resumed[resumed.index("--resume") + 1] == BODY["session_id"]
    assert "--session-id" not in resumed and "--model" not in resumed


async def test_chat_streams_claude_output(bridge, aiohttp_client, tmp_path) -> None:
    client = await aiohttp_client(bridge.make_app("tok"))
    assert (await client.post("/chat", json=BODY)).status == 401
    resp = await client.post("/chat", json=BODY, headers={"Authorization": "Bearer tok"})
    assert resp.status == 200
    lines = [json.loads(line) for line in (await resp.text()).splitlines()]
    assert [line["type"] for line in lines] == ["system", "assistant", "result"]
    assert calls(tmp_path)[0][:2] == ["-p", "accendi la luce"]


async def test_chat_reports_claude_failure(bridge, aiohttp_client, monkeypatch) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_FAIL", "1")
    client = await aiohttp_client(bridge.make_app("tok"))
    resp = await client.post("/chat", json=BODY, headers={"Authorization": "Bearer tok"})
    last = json.loads((await resp.text()).splitlines()[-1])
    assert last == {"type": "bridge_error", "message": "Invalid API key · Please run /login"}


@pytest.mark.parametrize(("logged_in", "expected"), [("1", True), ("0", False)])
async def test_health_reports_login(bridge, aiohttp_client, monkeypatch, logged_in, expected) -> None:
    monkeypatch.setenv("FAKE_CLAUDE_LOGGED_IN", logged_in)
    client = await aiohttp_client(bridge.make_app("tok"))
    resp = await client.get("/health", headers={"Authorization": "Bearer tok"})
    assert (await resp.json())["logged_in"] is expected


@pytest.mark.parametrize(("code", "expected"), [("good-code", True), ("bad-code", False)])
async def test_sign_in_without_a_terminal(bridge, aiohttp_client, code, expected) -> None:
    """The bridge drives `claude auth login`: link out, code in."""
    client = await aiohttp_client(bridge.make_app("tok"))
    auth = {"Authorization": "Bearer tok"}
    assert (await client.post("/login/start")).status == 401

    resp = await client.post("/login/start", headers=auth)
    assert (await resp.json()) == {
        "ok": True,
        "url": "https://claude.ai/oauth/authorize?code=true&client_id=abc&state=xyz",
    }
    resp = await client.post("/login/code", json={"code": code}, headers=auth)
    assert (await resp.json())["logged_in"] is expected

    # The login is single use.
    resp = await client.post("/login/code", json={"code": code}, headers=auth)
    assert resp.status == 409
