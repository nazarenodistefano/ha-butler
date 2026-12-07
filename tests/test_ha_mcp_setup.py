"""HA Butler installs and configures ha-mcp itself, so the user installs one thing."""

import io
import json
import tarfile
from unittest.mock import AsyncMock, patch

import pytest

from custom_components.ha_butler import ha_mcp_setup
from custom_components.ha_butler.const import DOMAIN
from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import llm
from homeassistant.setup import async_setup_component

VERSION = ha_mcp_setup.HA_MCP_VERSION
PREFIX = f"ha-mcp-{VERSION}/custom_components/ha_mcp_tools/"


def make_tarball(extra=None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:

        def add(name: str, body: bytes = b"x") -> None:
            info = tarfile.TarInfo(name)
            info.size = len(body)
            tar.addfile(info, io.BytesIO(body))

        add(PREFIX + "manifest.json", json.dumps({"domain": "ha_mcp_tools", "version": VERSION}).encode())
        add(PREFIX + "__init__.py", b"# ha-mcp")
        add(PREFIX + "translations/it.json", b"{}")
        add(f"ha-mcp-{VERSION}/src/ha_mcp/server.py", b"not ours")
        add(PREFIX + "../../evil.py", b"escape")
        link = tarfile.TarInfo(PREFIX + "link")
        link.type = tarfile.SYMTYPE
        link.linkname = "/etc/passwd"
        tar.addfile(link)
        for name, body in (extra or {}).items():
            add(name, body)
    return buf.getvalue()


@pytest.fixture
def config_dir(hass, tmp_path):
    hass.config.config_dir = str(tmp_path)
    return tmp_path


@pytest.fixture
def supported():
    with patch.object(ha_mcp_setup, "ha_supported", return_value=True):
        yield


def test_extract_only_takes_the_integration_folder(tmp_path) -> None:
    written = ha_mcp_setup.extract_component(make_tarball(), VERSION, tmp_path)
    files = sorted(str(p.relative_to(tmp_path)) for p in tmp_path.rglob("*") if p.is_file())
    assert files == ["__init__.py", "manifest.json", "translations/it.json"]
    assert written == 3
    assert not (tmp_path.parent / "evil.py").exists()


def test_extract_refuses_a_package_without_the_integration(tmp_path) -> None:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        info = tarfile.TarInfo("ha-mcp-x/README.md")
        tar.addfile(info, io.BytesIO(b""))
    with pytest.raises(ha_mcp_setup.HaMcpSetupError):
        ha_mcp_setup.extract_component(buf.getvalue(), VERSION, tmp_path)


def test_ha_version_gate() -> None:
    assert ha_mcp_setup.ha_supported("2026.12.0")
    assert ha_mcp_setup.ha_supported("2027.1.1")
    assert not ha_mcp_setup.ha_supported("2026.11.3")


async def test_install_downloads_and_asks_for_restart(hass, config_dir, supported, aioclient_mock) -> None:
    url = ha_mcp_setup.TARBALL_URL.format(version=VERSION)
    aioclient_mock.get(url, content=make_tarball())

    assert (await ha_mcp_setup.async_status(hass))["state"] == "not_installed"
    status = await ha_mcp_setup.async_install(hass)

    target = config_dir / "custom_components" / "ha_mcp_tools"
    assert (target / "manifest.json").exists()
    assert (target / ha_mcp_setup.MARKER).read_text().strip() == VERSION
    assert status["state"] == "needs_restart"
    assert status["managed"] is True
    assert sorted(p.name for p in (config_dir / "custom_components").iterdir()) == ["ha_mcp_tools"]

    # Our own copy can be replaced (updates).
    status = await ha_mcp_setup.async_install(hass)
    assert status["installed_version"] == VERSION


async def test_install_never_touches_a_copy_the_user_installed(hass, config_dir, supported) -> None:
    target = config_dir / "custom_components" / "ha_mcp_tools"
    target.mkdir(parents=True)
    (target / "manifest.json").write_text(json.dumps({"version": "9.0.0"}))
    with pytest.raises(ha_mcp_setup.HaMcpSetupError, match="HACS"):
        await ha_mcp_setup.async_install(hass)
    assert json.loads((target / "manifest.json").read_text())["version"] == "9.0.0"


async def test_install_reports_download_errors(hass, config_dir, supported, aioclient_mock) -> None:
    aioclient_mock.get(ha_mcp_setup.TARBALL_URL.format(version=VERSION), status=404)
    with pytest.raises(ha_mcp_setup.HaMcpSetupError, match="404"):
        await ha_mcp_setup.async_install(hass)
    assert not (config_dir / "custom_components" / "ha_mcp_tools").exists()


async def test_unsupported_home_assistant(hass, config_dir) -> None:
    with patch.object(ha_mcp_setup, "HA_VERSION", "2026.11.0"):
        status = await ha_mcp_setup.async_status(hass)
    assert status["state"] == "unsupported"


async def test_ready_when_ha_mcp_api_is_registered(hass, config_dir) -> None:
    class Api(llm.API):
        async def async_get_api_instance(self, llm_context):  # pragma: no cover - not called
            raise NotImplementedError

    llm.async_register_api(hass, Api(hass=hass, id="ha_mcp_tools-abc-toolsearch", name="HA-MCP"))
    assert (await ha_mcp_setup.async_status(hass))["state"] == "ready"


async def test_configure_creates_the_local_server_entry(hass, config_dir, hass_admin_user) -> None:
    flow = hass.config_entries.flow
    statuses = [{"state": "needs_setup"}, {"state": "starting"}]
    init = AsyncMock(return_value={"type": FlowResultType.MENU, "flow_id": "f1"})
    configure = AsyncMock(
        side_effect=[
            {"type": FlowResultType.FORM, "flow_id": "f1", "step_id": "server"},
            {"type": FlowResultType.CREATE_ENTRY, "flow_id": "f1"},
        ]
    )
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(side_effect=statuses)),
        patch.object(flow, "async_init", init),
        patch.object(flow, "async_configure", configure),
    ):
        status = await ha_mcp_setup.async_configure(hass, hass_admin_user.id)

    assert status["state"] == "starting"
    assert init.call_args.args == ("ha_mcp_tools",)
    assert configure.call_args_list[0].args == ("f1", {"next_step_id": "server"})
    sent = configure.call_args_list[1].args[1]
    assert sent["remote_access"] == "disabled"
    assert sent["bind_host"] == "127.0.0.1"
    refresh = hass.auth.async_validate_access_token(sent["admin_token"])
    assert refresh.user.id == hass_admin_user.id
    assert refresh.token_type == TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN
    assert refresh.client_name == ha_mcp_setup.TOKEN_NAME


async def test_configure_failure_revokes_the_token(hass, config_dir, hass_admin_user) -> None:
    flow = hass.config_entries.flow
    configure = AsyncMock(
        return_value={
            "type": FlowResultType.FORM,
            "flow_id": "f1",
            "step_id": "server",
            "errors": {"base": "invalid_token"},
        }
    )
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(return_value={"state": "needs_setup"})),
        patch.object(
            flow,
            "async_init",
            AsyncMock(return_value={"type": FlowResultType.FORM, "flow_id": "f1", "step_id": "server"}),
        ),
        patch.object(flow, "async_configure", configure),
        patch.object(flow, "async_abort") as abort,
        pytest.raises(ha_mcp_setup.HaMcpSetupError, match="invalid_token"),
    ):
        await ha_mcp_setup.async_configure(hass, hass_admin_user.id)
    abort.assert_called_once_with("f1")
    assert not [t for t in hass_admin_user.refresh_tokens.values() if t.client_name == ha_mcp_setup.TOKEN_NAME]


async def test_configure_refuses_non_admins(hass, config_dir, hass_read_only_user) -> None:
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(return_value={"state": "needs_setup"})),
        pytest.raises(ha_mcp_setup.HaMcpSetupError, match="amministratore"),
    ):
        await ha_mcp_setup.async_configure(hass, hass_read_only_user.id)


async def test_websocket_status(hass, config_dir, hass_ws_client) -> None:
    assert await async_setup_component(hass, DOMAIN, {})
    ws = await hass_ws_client(hass)
    await ws.send_json({"id": 1, "type": "ha_butler/ha_mcp/status"})
    msg = await ws.receive_json()
    assert msg["success"]
    assert msg["result"]["pinned_version"] == VERSION
    assert msg["result"]["state"] in {"unsupported", "not_installed"}


async def test_auto_setup_connects_ha_mcp_with_a_local_only_user(hass, config_dir) -> None:
    configure = AsyncMock(return_value={"state": "starting"})
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(return_value={"state": "needs_setup"})),
        patch.object(ha_mcp_setup, "async_configure", configure),
    ):
        await ha_mcp_setup.async_auto_setup(hass)
        await ha_mcp_setup.async_auto_setup(hass)  # a second start reuses the same account

    users = [u for u in await hass.auth.async_get_users() if u.name == ha_mcp_setup.SERVICE_USER_NAME]
    assert len(users) == 1
    assert users[0].is_admin and users[0].local_only and not users[0].credentials
    assert [c.args[1] for c in configure.call_args_list] == [users[0].id, users[0].id]


async def test_auto_setup_downloads_a_missing_ha_mcp(hass, config_dir) -> None:
    install = AsyncMock()
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(return_value={"state": "not_installed"})),
        patch.object(ha_mcp_setup, "async_install", install),
    ):
        await ha_mcp_setup.async_auto_setup(hass)
    install.assert_awaited_once()


async def test_auto_setup_failure_is_only_logged(hass, config_dir, caplog) -> None:
    with (
        patch.object(ha_mcp_setup, "async_status", AsyncMock(return_value={"state": "not_installed"})),
        patch.object(ha_mcp_setup, "async_install", AsyncMock(side_effect=ha_mcp_setup.HaMcpSetupError("offline"))),
    ):
        await ha_mcp_setup.async_auto_setup(hass)
    assert "offline" in caplog.text
