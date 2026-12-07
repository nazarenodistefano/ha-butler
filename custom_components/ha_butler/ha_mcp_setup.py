"""Install and configure ha-mcp for the user, so HA Butler is a single install.

ha-mcp (homeassistant-ai/ha-mcp, MIT) ships its tools as the custom integration
``ha_mcp_tools``. HACS installs one integration per repository and has no
dependencies, so instead of asking the user to add a second repository we:

1. download the pinned ha-mcp release from GitHub and copy its
   ``custom_components/ha_mcp_tools`` folder next to ours (a marker file says
   we manage it, so we never touch a copy the user installed themselves);
2. ask for one Home Assistant restart, which is what loads a new integration;
3. create ha-mcp's in-process server entry, loopback only and with remote
   access off, with a long-lived token of a local-only "HA Butler" admin
   account (it has no password, so nobody can sign in with it; delete it under
   Settings > People > Users to revoke). This happens on its own when HA Butler
   starts; the panel button does the same with the clicking admin's account.

After that ha-mcp registers its tools as an LLM API and tools.py picks them up.
"""

from __future__ import annotations

from datetime import timedelta
import io
import json
import logging
from pathlib import Path, PurePosixPath
import shutil
import tarfile
from typing import Any

import aiohttp
from awesomeversion import AwesomeVersion

from homeassistant.const import __version__ as HA_VERSION
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import llm
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import IntegrationNotFound, async_get_integration

from .const import HA_MCP_API_PREFIX

_LOGGER = logging.getLogger(__name__)

HA_MCP_DOMAIN = "ha_mcp_tools"
HA_MCP_VERSION = "9.4.0"
HA_MCP_MIN_HA = "2026.12.0b0"
HA_MCP_REPO_URL = "https://github.com/homeassistant-ai/ha-mcp"
TARBALL_URL = "https://codeload.github.com/homeassistant-ai/ha-mcp/tar.gz/refs/tags/v{version}"
MARKER = ".installed_by_ha_butler"
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
TOKEN_NAME = "HA Butler (ha-mcp)"
SERVICE_USER_NAME = "HA Butler"

STATE_READY = "ready"
STATE_UNSUPPORTED = "unsupported"
STATE_NOT_INSTALLED = "not_installed"
STATE_NEEDS_RESTART = "needs_restart"
STATE_NEEDS_SETUP = "needs_setup"
STATE_STARTING = "starting"


class HaMcpSetupError(HomeAssistantError):
    """Installing or configuring ha-mcp failed; the message is shown to the user."""


def _target(hass: HomeAssistant) -> Path:
    return Path(hass.config.path("custom_components", HA_MCP_DOMAIN))


def _read_folder(path: Path) -> tuple[str | None, bool]:
    """Version in the installed manifest, and whether we installed it."""
    try:
        version = json.loads((path / "manifest.json").read_text()).get("version")
    except (OSError, ValueError):
        return None, False
    return version, (path / MARKER).exists()


def ha_supported(version: str = HA_VERSION) -> bool:
    return AwesomeVersion(version) >= AwesomeVersion(HA_MCP_MIN_HA)


async def async_status(hass: HomeAssistant) -> dict[str, Any]:
    """Where the user is in the ha-mcp setup, for the panel."""
    folder_version, managed = await hass.async_add_executor_job(_read_folder, _target(hass))
    status: dict[str, Any] = {
        "pinned_version": HA_MCP_VERSION,
        "installed_version": folder_version,
        "managed": managed,
        "repo_url": HA_MCP_REPO_URL,
        "update_available": bool(
            managed and folder_version and AwesomeVersion(folder_version) < AwesomeVersion(HA_MCP_VERSION)
        ),
    }
    if any(api.id.startswith(HA_MCP_API_PREFIX) for api in llm.async_get_apis(hass)):
        return {**status, "state": STATE_READY}
    if not ha_supported():
        return {**status, "state": STATE_UNSUPPORTED, "min_ha": HA_MCP_MIN_HA, "ha_version": HA_VERSION}

    try:
        integration = await async_get_integration(hass, HA_MCP_DOMAIN)
    except IntegrationNotFound:
        state = STATE_NEEDS_RESTART if folder_version else STATE_NOT_INSTALLED
        return {**status, "state": state}
    if folder_version and integration.version and str(integration.version) != folder_version:
        # A newer copy is on disk than the one Home Assistant loaded.
        return {**status, "state": STATE_NEEDS_RESTART}

    servers = [e for e in hass.config_entries.async_entries(HA_MCP_DOMAIN) if e.data.get("entry_type") == "server"]
    if not servers:
        return {**status, "state": STATE_NEEDS_SETUP}
    return {**status, "state": STATE_STARTING, "entry_state": servers[0].state.value}


def _safe_relative(name: str, prefix: str) -> PurePosixPath | None:
    """The member's path under prefix, or None if it is outside it or unsafe."""
    if not name.startswith(prefix):
        return None
    rel = PurePosixPath(name[len(prefix) :])
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        return None
    return rel


def extract_component(data: bytes, version: str, dest: Path) -> int:
    """Write custom_components/ha_mcp_tools from the release tarball into dest.

    Only regular files and folders under that one directory are taken; links,
    devices and paths that would escape dest are skipped. Returns files written.
    """
    prefix = f"ha-mcp-{version}/custom_components/{HA_MCP_DOMAIN}/"
    written = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            rel = _safe_relative(member.name, prefix)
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
                with source, open(out, "wb") as target:
                    shutil.copyfileobj(source, target)
                written += 1
    if not (dest / "manifest.json").exists():
        raise HaMcpSetupError("Il pacchetto di ha-mcp scaricato non contiene l'integrazione attesa")
    return written


def _install_files(hass_config_dir: str, data: bytes, version: str) -> None:
    components = Path(hass_config_dir, "custom_components")
    components.mkdir(parents=True, exist_ok=True)
    target = components / HA_MCP_DOMAIN
    staging = components / f".{HA_MCP_DOMAIN}.new"
    old = components / f".{HA_MCP_DOMAIN}.old"
    for leftover in (staging, old):
        shutil.rmtree(leftover, ignore_errors=True)
    staging.mkdir()
    try:
        extract_component(data, version, staging)
        (staging / MARKER).write_text(f"{version}\n")
        if target.exists():
            target.rename(old)
        staging.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


async def async_install(hass: HomeAssistant, version: str = HA_MCP_VERSION) -> dict[str, Any]:
    """Download ha-mcp and put its integration in custom_components."""
    if not ha_supported():
        raise HaMcpSetupError(f"ha-mcp richiede Home Assistant {HA_MCP_MIN_HA} o successivo")
    folder_version, managed = await hass.async_add_executor_job(_read_folder, _target(hass))
    if folder_version and not managed:
        raise HaMcpSetupError(
            "ha-mcp è già installato (per esempio da HACS): HA Butler non lo modifica. Aggiornalo da lì."
        )

    session = async_get_clientsession(hass)
    try:
        async with session.get(TARBALL_URL.format(version=version), timeout=aiohttp.ClientTimeout(total=180)) as resp:
            if resp.status != 200:
                raise HaMcpSetupError(f"Download di ha-mcp non riuscito (HTTP {resp.status})")
            chunks, size = [], 0
            async for chunk in resp.content.iter_chunked(1 << 16):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise HaMcpSetupError("Il pacchetto di ha-mcp è più grande del previsto: download interrotto")
                chunks.append(chunk)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise HaMcpSetupError(f"Non riesco a scaricare ha-mcp da GitHub: {err}") from err

    await hass.async_add_executor_job(_install_files, hass.config.config_dir, b"".join(chunks), version)
    _LOGGER.info("Installed ha-mcp %s into custom_components; a restart loads it", version)
    return await async_status(hass)


async def _async_long_lived_token(hass: HomeAssistant, user_id: str) -> tuple[str, str]:
    from homeassistant.auth.models import TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN

    user = await hass.auth.async_get_user(user_id)
    if user is None or not user.is_admin or user.system_generated:
        raise HaMcpSetupError("Serve un account amministratore per collegare ha-mcp")
    taken = {rt.client_name for rt in user.refresh_tokens.values()}
    name, n = TOKEN_NAME, 1
    while name in taken:
        n += 1
        name = f"{TOKEN_NAME} {n}"
    refresh = await hass.auth.async_create_refresh_token(
        user,
        client_name=name,
        token_type=TOKEN_TYPE_LONG_LIVED_ACCESS_TOKEN,
        access_token_expiration=timedelta(days=3650),
    )
    return hass.auth.async_create_access_token(refresh), refresh.id


async def async_configure(hass: HomeAssistant, user_id: str) -> dict[str, Any]:
    """Create ha-mcp's in-process server entry, local only, for this admin."""
    status = await async_status(hass)
    if status["state"] != STATE_NEEDS_SETUP:
        return status

    token, refresh_id = await _async_long_lived_token(hass, user_id)
    flow_id = None
    try:
        result = await hass.config_entries.flow.async_init(HA_MCP_DOMAIN, context={"source": "user"})
        flow_id = result.get("flow_id")
        if result["type"] is FlowResultType.MENU:
            result = await hass.config_entries.flow.async_configure(flow_id, {"next_step_id": "server"})
        if result["type"] is FlowResultType.FORM and result["step_id"] == "server":
            result = await hass.config_entries.flow.async_configure(
                flow_id, {"admin_token": token, "remote_access": "disabled", "bind_host": "127.0.0.1"}
            )
        if result["type"] is not FlowResultType.CREATE_ENTRY:
            detail = result.get("reason") or result.get("errors") or result.get("step_id")
            raise HaMcpSetupError(f"La configurazione di ha-mcp si è fermata ({detail}): completala da Integrazioni")
        flow_id = None
    except Exception:
        if flow_id is not None:
            try:
                hass.config_entries.flow.async_abort(flow_id)
            except Exception:  # noqa: BLE001 - already finished or gone
                pass
        refresh = hass.auth.async_get_refresh_token(refresh_id)
        if refresh is not None:
            hass.auth.async_remove_refresh_token(refresh)
        raise
    return await async_status(hass)


async def _async_service_user(hass: HomeAssistant):
    """The administrator account ha-mcp acts as: local only, it cannot sign in."""
    from homeassistant.auth.const import GROUP_ID_ADMIN

    for user in await hass.auth.async_get_users():
        if user.name == SERVICE_USER_NAME and user.is_active and user.is_admin and not user.system_generated:
            return user
    return await hass.auth.async_create_user(SERVICE_USER_NAME, group_ids=[GROUP_ID_ADMIN], local_only=True)


async def async_auto_setup(hass: HomeAssistant) -> None:
    """Do every ha-mcp step that needs no restart, without asking.

    Downloads ha-mcp if it is missing (the panel then offers the restart) and
    connects it once Home Assistant has loaded it.
    """
    try:
        status = await async_status(hass)
        if status["state"] == STATE_NOT_INSTALLED or status.get("update_available"):
            await async_install(hass)
        elif status["state"] == STATE_NEEDS_SETUP:
            user = await _async_service_user(hass)
            await async_configure(hass, user.id)
            _LOGGER.info("ha-mcp connected to Home Assistant as the local-only user %s", SERVICE_USER_NAME)
    except HomeAssistantError as err:
        _LOGGER.warning("Automatic ha-mcp setup did not finish (%s); the Butler panel offers it", err)
