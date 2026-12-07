"""The add-on puts HA Butler and ha-mcp into Home Assistant."""

import io
import json
from pathlib import Path
import sys
import tarfile

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))
import installer  # noqa: E402


def tarball(top: str, files: dict[str, str], links: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tar:
        root = tarfile.TarInfo(top)
        root.type = tarfile.DIRTYPE
        tar.addfile(root)
        for name, text in files.items():
            data = text.encode()
            info = tarfile.TarInfo(f"{top}/{name}")
            info.size = len(data)
            tar.addfile(info, io.BytesIO(data))
        for name, target in (links or {}).items():
            info = tarfile.TarInfo(f"{top}/{name}")
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return buf.getvalue()


def butler_release(version: str, mcp: str = "9.4.0") -> bytes:
    return tarball(
        f"ha-butler-{version}",
        {
            "custom_components/ha_butler/manifest.json": json.dumps({"domain": "ha_butler", "version": version}),
            "custom_components/ha_butler/ha_mcp_setup.py": f'HA_MCP_VERSION = "{mcp}"\nHA_MCP_MIN_HA = "2026.12.0b0"\n',
            "README.md": "x",
        },
        links={"custom_components/ha_butler/evil": "/etc/passwd"},
    )


def mcp_release(version: str) -> bytes:
    return tarball(
        f"ha-mcp-{version}",
        {
            "custom_components/ha_mcp_tools/manifest.json": json.dumps({"domain": "ha_mcp_tools", "version": version}),
            "custom_components/ha_mcp_tools/__init__.py": "",
            "custom_components/../../escape.txt": "no",
        },
    )


def test_versions() -> None:
    v = installer.parse_version
    assert v("v0.3.1") == v("0.3.1") > v("0.3")
    assert v("2026.12.0") > v("2026.12.0b0") > v("2026.11.4")
    assert v("0.10.0") > v("0.9.9")


@pytest.fixture
def fake_github(monkeypatch):
    releases = {"tag": "v0.4.0", "files": {}}

    async def latest(http):
        return releases["tag"]

    async def download(http, url):
        releases.setdefault("downloads", []).append(url)
        return releases["files"][url]

    monkeypatch.setattr(installer, "_latest_tag", latest)
    monkeypatch.setattr(installer, "_download", download)
    return releases


def url(repo, tag):
    return installer.TARBALL.format(repo=repo, tag=tag)


async def test_first_install_puts_both_and_asks_for_restart(tmp_path, fake_github) -> None:
    fake_github["files"] = {
        url(installer.BUTLER_REPO, "v0.4.0"): butler_release("0.4.0"),
        url(installer.HA_MCP_REPO, "v9.4.0"): mcp_release("9.4.0"),
    }
    assert await installer.install(tmp_path, "2026.12.0") is True
    cc = tmp_path / "custom_components"
    assert installer.read_installed(cc / "ha_butler") == ("0.4.0", True)
    assert installer.read_installed(cc / "ha_mcp_tools") == ("9.4.0", True)
    assert not (cc / "ha_butler" / "evil").exists()
    assert not (tmp_path / "escape.txt").exists()
    assert sorted(p.name for p in cc.iterdir()) == ["ha_butler", "ha_mcp_tools"]

    # Second start with nothing new: no download of ha-mcp, no restart.
    fake_github["downloads"] = []
    assert await installer.install(tmp_path, "2026.12.0") is False
    assert fake_github["downloads"] == [url(installer.BUTLER_REPO, "v0.4.0")]


async def test_update_needs_no_restart_and_hacs_copies_are_left_alone(tmp_path, fake_github) -> None:
    cc = tmp_path / "custom_components"
    (cc / "ha_butler").mkdir(parents=True)
    (cc / "ha_butler" / "manifest.json").write_text(json.dumps({"version": "0.3.0"}))
    (cc / "ha_butler" / installer.MARKER).write_text("0.3.0")
    (cc / "ha_mcp_tools").mkdir()
    (cc / "ha_mcp_tools" / "manifest.json").write_text(json.dumps({"version": "9.0.0"}))  # from HACS
    fake_github["files"] = {url(installer.BUTLER_REPO, "v0.4.0"): butler_release("0.4.0")}

    assert await installer.install(tmp_path, "2026.12.0") is False
    assert installer.read_installed(cc / "ha_butler") == ("0.4.0", True)
    assert installer.read_installed(cc / "ha_mcp_tools") == ("9.0.0", False)


async def test_old_home_assistant_gets_butler_without_ha_mcp(tmp_path, fake_github) -> None:
    fake_github["files"] = {url(installer.BUTLER_REPO, "v0.4.0"): butler_release("0.4.0")}
    assert await installer.install(tmp_path, "2026.11.3") is True
    assert not (tmp_path / "custom_components" / "ha_mcp_tools").exists()
