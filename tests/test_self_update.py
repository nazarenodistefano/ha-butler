"""A copy installed by the add-on announces and installs new releases itself."""

import io
import json
import tarfile
from unittest.mock import AsyncMock, patch

from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ha_butler import self_update
from custom_components.ha_butler.const import DOMAIN, VERSION
from homeassistant.helpers import issue_registry as ir

NEW = "9.9.9"


def release_tarball() -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        for name, body in {
            f"ha-butler-{NEW}/custom_components/ha_butler/manifest.json": json.dumps({"version": NEW}),
            f"ha-butler-{NEW}/custom_components/ha_butler/ha_mcp_setup.py": 'HA_MCP_VERSION = "9.5.0"\n',
            f"ha-butler-{NEW}/custom_components/ha_butler/../../../evil.py": "no",
            f"ha-butler-{NEW}/README.md": "x",
        }.items():
            data = body.encode()
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
    return buf.getvalue()


def test_install_swaps_the_folder_and_keeps_the_marker(tmp_path) -> None:
    target = tmp_path / "custom_components" / "ha_butler"
    target.mkdir(parents=True)
    (target / "old.py").write_text("old")
    pinned = self_update._install(target, release_tarball(), NEW)
    assert pinned == "9.5.0"
    assert json.loads((target / "manifest.json").read_text())["version"] == NEW
    assert (target / ".installed_by_ha_butler").read_text().strip() == NEW
    assert not (target / "old.py").exists()
    assert not (tmp_path / "evil.py").exists()
    assert sorted(p.name for p in target.parent.iterdir()) == ["ha_butler"]


async def _setup(hass, addon: bool, aioclient_mock):
    aioclient_mock.get(
        self_update.LATEST_RELEASE_URL,
        json={"tag_name": f"v{NEW}", "body": "Novità", "html_url": "https://example.invalid/r"},
    )
    entry = MockConfigEntry(domain=DOMAIN, data={"provider": "anthropic", "api_key": "k", "model": "m"})
    entry.add_to_hass(hass)
    with (
        patch("custom_components.ha_butler.async_create_client", return_value=object()),
        patch("custom_components.ha_butler.update.installed_by_addon", return_value=addon),
        patch("custom_components.ha_butler.async_auto_setup", AsyncMock()),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return [s for s in hass.states.async_all("update")]


async def test_addon_copy_shows_the_new_release(hass, aioclient_mock) -> None:
    states = await _setup(hass, True, aioclient_mock)
    assert len(states) == 1
    state = states[0]
    assert state.state == "on"
    assert state.attributes["installed_version"] == VERSION
    assert state.attributes["latest_version"] == NEW

    with patch("custom_components.ha_butler.update.async_install_release", AsyncMock()) as install:
        await hass.services.async_call("update", "install", {"entity_id": state.entity_id}, blocking=True)
    assert install.await_args.args[1]["tag"] == f"v{NEW}"
    assert hass.states.get(state.entity_id).state == "off"


async def test_hacs_copy_has_no_extra_update_entity(hass, aioclient_mock) -> None:
    assert await _setup(hass, False, aioclient_mock) == []


async def test_install_release_asks_for_a_restart(hass, aioclient_mock, tmp_path) -> None:
    aioclient_mock.get(self_update.TARBALL_URL.format(tag=f"v{NEW}"), content=release_tarball())
    target = tmp_path / "ha_butler"
    target.mkdir()
    with (
        patch.object(self_update, "component_dir", return_value=target),
        patch.object(
            self_update.ha_mcp_setup,
            "async_status",
            AsyncMock(return_value={"managed": True, "installed_version": "9.4.0"}),
        ),
        patch.object(self_update.ha_mcp_setup, "async_install", AsyncMock()) as mcp_install,
    ):
        await self_update.async_install_release(hass, {"tag": f"v{NEW}", "version": NEW})
    mcp_install.assert_awaited_once_with(hass, "9.5.0")
    assert ir.async_get(hass).async_get_issue(DOMAIN, self_update.RESTART_ISSUE) is not None
