"""Install HA Butler and ha-mcp into Home Assistant from the add-on.

So that a person only has to install this add-on: on start it puts the latest
HA Butler release and the ha-mcp version that release asks for into
/config/custom_components, then restarts Home Assistant once so both load.

A folder that we did not install (no marker file, for example one from HACS)
is never touched. Later releases are copied in on the next add-on start and
load with the next restart of Home Assistant.
"""

from __future__ import annotations

import io
import json
import logging
from pathlib import Path, PurePosixPath
import re
import shutil
import tarfile

from aiohttp import ClientSession, ClientTimeout

_LOGGER = logging.getLogger("butler-installer")

BUTLER_REPO = "nazarenodistefano/ha-butler"
BUTLER_DOMAIN = "ha_butler"
HA_MCP_REPO = "homeassistant-ai/ha-mcp"
HA_MCP_DOMAIN = "ha_mcp_tools"
MARKER = ".installed_by_ha_butler"
MAX_DOWNLOAD_BYTES = 60 * 1024 * 1024
LATEST_RELEASE = f"https://api.github.com/repos/{BUTLER_REPO}/releases/latest"
TARBALL = "https://codeload.github.com/{repo}/tar.gz/refs/tags/{tag}"
HA_MCP_VERSION_RE = re.compile(r'^HA_MCP_VERSION = "([0-9][^"]*)"', re.M)
HA_MCP_MIN_HA_RE = re.compile(r'^HA_MCP_MIN_HA = "([0-9][^"]*)"', re.M)


class InstallError(Exception):
    """A download or an archive was not what we expected."""


def parse_version(text: str | None) -> tuple:
    """Order versions like 2026.12.0 or 0.3.1; 2026.12.0b0 comes before 2026.12.0."""
    if not text:
        return ()
    numbers, pre = [], 0
    for piece in str(text).lstrip("v").split("."):
        match = re.match(r"\d+", piece)
        if not match:
            break
        numbers.append(int(match.group()))
        if match.end() != len(piece):  # 0b0, 1rc2: a pre-release of this number
            pre = -1
            break
    numbers += [0] * (3 - len(numbers))
    return (*numbers, pre)


def read_installed(folder: Path) -> tuple[str | None, bool]:
    """Version in the installed manifest, and whether we installed it."""
    try:
        version = json.loads((folder / "manifest.json").read_text()).get("version")
    except (OSError, ValueError):
        return None, False
    return version, (folder / MARKER).exists()


def _safe_relative(name: str, prefix: str) -> PurePosixPath | None:
    if not name.startswith(prefix):
        return None
    rel = PurePosixPath(name[len(prefix) :])
    if not rel.parts or rel.is_absolute() or ".." in rel.parts:
        return None
    return rel


def extract_component(data: bytes, domain: str, dest: Path) -> int:
    """Copy <top>/custom_components/<domain>/ from a GitHub tarball into dest.

    Only regular files and folders are taken; links and paths that would leave
    dest are skipped.
    """
    written = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        prefix = None
        for member in tar:
            if prefix is None:
                prefix = f"{member.name.split('/')[0]}/custom_components/{domain}/"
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
        raise InstallError(f"The archive has no custom_components/{domain}")
    return written


def install_component(config_dir: Path, domain: str, data: bytes, version: str) -> None:
    """Swap in the new folder in one rename, keeping our marker."""
    components = config_dir / "custom_components"
    components.mkdir(parents=True, exist_ok=True)
    target = components / domain
    staging = components / f".{domain}.new"
    old = components / f".{domain}.old"
    for leftover in (staging, old):
        shutil.rmtree(leftover, ignore_errors=True)
    staging.mkdir()
    try:
        extract_component(data, domain, staging)
        (staging / MARKER).write_text(f"{version}\n")
        if target.exists():
            target.rename(old)
        staging.rename(target)
    finally:
        shutil.rmtree(staging, ignore_errors=True)
        shutil.rmtree(old, ignore_errors=True)


def wanted(folder: Path, version: str) -> str | None:
    """Why the folder should be (re)installed with version, or None to leave it."""
    installed, ours = read_installed(folder)
    if installed is None:
        return "new"
    if not ours:
        return None  # installed by the person or by HACS: theirs to update
    if parse_version(installed) < parse_version(version):
        return "update"
    return None


async def _download(http: ClientSession, url: str) -> bytes:
    async with http.get(url, timeout=ClientTimeout(total=300)) as resp:
        if resp.status != 200:
            raise InstallError(f"Download failed: HTTP {resp.status} for {url}")
        chunks, size = [], 0
        async for chunk in resp.content.iter_chunked(1 << 16):
            size += len(chunk)
            if size > MAX_DOWNLOAD_BYTES:
                raise InstallError(f"Download too large: {url}")
            chunks.append(chunk)
    return b"".join(chunks)


async def _latest_tag(http: ClientSession) -> str:
    async with http.get(LATEST_RELEASE, headers={"Accept": "application/vnd.github+json"}) as resp:
        if resp.status != 200:
            raise InstallError(f"Cannot read the latest HA Butler release: HTTP {resp.status}")
        return (await resp.json())["tag_name"]


async def install(config_dir: Path, ha_version: str | None) -> bool:
    """Install or update both integrations. True when a new one needs a restart."""
    needs_restart = False
    async with ClientSession() as http:
        tag = await _latest_tag(http)
        version = tag.lstrip("v")
        butler = config_dir / "custom_components" / BUTLER_DOMAIN
        data = await _download(http, TARBALL.format(repo=BUTLER_REPO, tag=tag))

        reason = wanted(butler, version)
        if reason:
            install_component(config_dir, BUTLER_DOMAIN, data, version)
            _LOGGER.info("HA Butler %s installed (%s)", version, reason)
            needs_restart |= reason == "new"
        else:
            _LOGGER.info("HA Butler already in place (%s)", read_installed(butler)[0])

        # The release says which ha-mcp it was tested with.
        setup = _member_text(data, f"custom_components/{BUTLER_DOMAIN}/ha_mcp_setup.py")
        mcp_version = _match(HA_MCP_VERSION_RE, setup)
        min_ha = _match(HA_MCP_MIN_HA_RE, setup)
        if not mcp_version:
            _LOGGER.warning("This HA Butler release names no ha-mcp version: skipping ha-mcp")
            return needs_restart
        if ha_version and min_ha and parse_version(ha_version) < parse_version(min_ha):
            _LOGGER.warning("ha-mcp needs Home Assistant %s (this is %s): skipping it", min_ha, ha_version)
            return needs_restart
        ha_mcp = config_dir / "custom_components" / HA_MCP_DOMAIN
        reason = wanted(ha_mcp, mcp_version)
        if reason:
            mcp_data = await _download(http, TARBALL.format(repo=HA_MCP_REPO, tag=f"v{mcp_version}"))
            install_component(config_dir, HA_MCP_DOMAIN, mcp_data, mcp_version)
            _LOGGER.info("ha-mcp %s installed (%s)", mcp_version, reason)
            needs_restart |= reason == "new"
    return needs_restart


def _member_text(data: bytes, path: str) -> str:
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as tar:
        for member in tar:
            if member.isfile() and member.name.split("/", 1)[-1] == path:
                source = tar.extractfile(member)
                return source.read().decode() if source else ""
    return ""


def _match(pattern: re.Pattern, text: str) -> str | None:
    match = pattern.search(text)
    return match.group(1) if match else None
