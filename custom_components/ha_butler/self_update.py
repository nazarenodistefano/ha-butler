"""Updates for a copy of HA Butler that the add-on installed.

HACS shows its own update for the copies it manages. A copy installed by the
add-on (it has the marker file) has nobody to announce new releases, so HA
Butler offers an update entity for it: Settings shows the new version, and
Install puts the release (and the ha-mcp version it pins) in place. A restart,
offered as a repair, loads it.
"""

from __future__ import annotations

import io
import logging
from pathlib import Path
import re
import shutil
import tarfile
from typing import Any

import aiohttp

from homeassistant.core import HomeAssistant
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import ha_mcp_setup
from .const import DOMAIN

_LOGGER = logging.getLogger(__name__)

REPO = "nazarenodistefano/ha-butler"
LATEST_RELEASE_URL = f"https://api.github.com/repos/{REPO}/releases/latest"
TARBALL_URL = "https://codeload.github.com/" + REPO + "/tar.gz/refs/tags/{tag}"
MAX_DOWNLOAD_BYTES = 30 * 1024 * 1024
RESTART_ISSUE = "restart_required"
HA_MCP_VERSION_RE = re.compile(r'^HA_MCP_VERSION = "([0-9][^"]*)"', re.M)


class UpdateError(Exception):
    """Downloading or installing a release failed."""


def component_dir() -> Path:
    return Path(__file__).parent


def installed_by_addon() -> bool:
    return (component_dir() / ha_mcp_setup.MARKER).exists()


async def async_latest_release(hass: HomeAssistant) -> dict[str, Any]:
    """Tag, version, notes and page of the newest release on GitHub."""
    session = async_get_clientsession(hass)
    headers = {"Accept": "application/vnd.github+json"}
    async with session.get(LATEST_RELEASE_URL, headers=headers, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        if resp.status != 200:
            raise UpdateError(f"GitHub HTTP {resp.status}")
        data = await resp.json()
    tag = data["tag_name"]
    return {"tag": tag, "version": tag.lstrip("v"), "notes": data.get("body") or "", "url": data.get("html_url")}


def _extract(data: bytes, dest: Path) -> str | None:
    """Write custom_components/ha_butler from the tarball into dest; return its pinned ha-mcp version."""
    pinned = None
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        prefix = None
        for member in tar:
            if prefix is None:
                prefix = f"{member.name.split('/')[0]}/custom_components/{DOMAIN}/"
            rel = ha_mcp_setup._safe_relative(member.name, prefix)  # noqa: SLF001
            if rel is None:
                continue
            out = dest.joinpath(*rel.parts)
            if member.isdir():
                out.mkdir(parents=True, exist_ok=True)
            elif member.isfile():
                out.parent.mkdir(parents=True, exist_ok=True)
                source = tar.extractfile(member)
                if source is None:
                    continue
                with source:
                    content = source.read()
                out.write_bytes(content)
                if rel.as_posix() == "ha_mcp_setup.py":
                    match = HA_MCP_VERSION_RE.search(content.decode(errors="replace"))
                    pinned = match.group(1) if match else None
    if not (dest / "manifest.json").exists():
        raise UpdateError("The release has no custom_components/ha_butler")
    return pinned


def _install(target: Path, data: bytes, version: str) -> str | None:
    """Swap the new folder in with one rename, keeping the add-on's marker."""
    parent = target.parent
    staging = parent / f".{DOMAIN}.new"
    old = parent / f".{DOMAIN}.old"
    for leftover in (staging, old):
        shutil.rmtree(leftover, ignore_errors=True)
    staging.mkdir()
    try:
        pinned = _extract(data, staging)
        (staging / ha_mcp_setup.MARKER).write_text(f"{version}\n")
        target.rename(old)
        staging.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)
    return pinned


async def async_install_release(hass: HomeAssistant, release: dict[str, Any]) -> None:
    """Put the release in place, update ha-mcp if it pins a newer one, ask for a restart."""
    session = async_get_clientsession(hass)
    url = TARBALL_URL.format(tag=release["tag"])
    try:
        async with session.get(url, timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise UpdateError(f"Download non riuscito (HTTP {resp.status})")
            data = await resp.content.read(MAX_DOWNLOAD_BYTES + 1)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise UpdateError(f"Non riesco a scaricare HA Butler da GitHub: {err}") from err
    if len(data) > MAX_DOWNLOAD_BYTES:
        raise UpdateError("Il pacchetto è più grande del previsto")

    pinned = await hass.async_add_executor_job(_install, component_dir(), data, release["version"])
    _LOGGER.info("HA Butler %s installed; a restart loads it", release["version"])

    status = await ha_mcp_setup.async_status(hass)
    if pinned and status.get("managed") and status.get("installed_version") != pinned:
        try:
            await ha_mcp_setup.async_install(hass, pinned)
        except ha_mcp_setup.HaMcpSetupError as err:
            _LOGGER.warning("ha-mcp %s not updated: %s", pinned, err)

    ir.async_create_issue(
        hass,
        DOMAIN,
        RESTART_ISSUE,
        is_fixable=True,
        severity=ir.IssueSeverity.WARNING,
        translation_key=RESTART_ISSUE,
        translation_placeholders={"version": release["version"]},
    )
