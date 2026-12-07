"""Bridge between HA Butler and the official Claude Code CLI.

Runs inside the add-on. HA Butler POSTs a chat message to /chat; we run
`claude -p` (unmodified, signed in with the person's own account) and stream
its stream-json output back line by line.

Claude Code gets no built-in tools (no shell, files or web). Its only tools
come from HA Butler's MCP endpoint in Home Assistant, which applies the
approval rules.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
import pty
import re
import secrets
import sys

from aiohttp import ClientSession, web
import installer

PORT = 8099
DATA = Path(os.environ.get("BUTLER_DATA", "/data"))
TOKEN_FILE = DATA / "bridge_token"
OPTIONS_FILE = DATA / "options.json"
WORKDIR = DATA / "workspace"
CLAUDE = os.environ.get("CLAUDE_BIN", "claude")
SUPERVISOR = "http://supervisor"
MCP_SERVER = "butler"

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
_LOGGER = logging.getLogger("butler-bridge")


def load_token() -> str:
    if TOKEN_FILE.exists():
        return TOKEN_FILE.read_text().strip()
    token = secrets.token_urlsafe(32)
    TOKEN_FILE.write_text(token)
    TOKEN_FILE.chmod(0o600)
    return token


def load_options() -> dict:
    try:
        return json.loads(OPTIONS_FILE.read_text())
    except (OSError, ValueError):
        return {}


def build_command(body: dict, options: dict) -> list[str]:
    """The claude -p command line for one chat turn."""
    mcp = body["mcp"]
    ha_url = str(options.get("ha_url") or "http://homeassistant:8123").rstrip("/")
    mcp_config = {
        "mcpServers": {
            MCP_SERVER: {
                "type": "http",
                "url": f"{ha_url}{mcp['path']}",
                "headers": {
                    "Authorization": f"Bearer {mcp['token']}",
                    "X-Butler-Session": mcp["butler_session"],
                },
            }
        }
    }
    cmd = [
        CLAUDE,
        "-p",
        body["message"],
        "--output-format",
        "stream-json",
        "--verbose",
        "--mcp-config",
        json.dumps(mcp_config),
        "--strict-mcp-config",
        "--tools",
        "",
        "--allowedTools",
        f"mcp__{MCP_SERVER}",
        "--permission-mode",
        "dontAsk",
        "--system-prompt",
        body.get("system") or "",
    ]
    cmd += ["--resume", body["session_id"]] if body.get("resume") else ["--session-id", body["session_id"]]
    model = body.get("model") or options.get("model")
    if model:
        cmd += ["--model", model]
    return cmd


def authorized(request: web.Request) -> bool:
    expected = f"Bearer {request.app['token']}"
    return secrets.compare_digest(request.headers.get("Authorization", ""), expected)


async def health(request: web.Request) -> web.Response:
    if not authorized(request):
        return web.Response(status=401)
    try:
        proc = await asyncio.create_subprocess_exec(
            CLAUDE, "auth", "status", stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.DEVNULL
        )
        out, _ = await asyncio.wait_for(proc.communicate(), 30)
        logged_in = proc.returncode == 0
        try:
            method = json.loads(out or b"{}").get("authMethod")
        except ValueError:
            method = None
    except (OSError, TimeoutError):
        return web.json_response({"ok": False, "logged_in": False, "error": "claude not available"})
    return web.json_response({"ok": True, "logged_in": logged_in, "auth_method": method})


async def chat(request: web.Request) -> web.StreamResponse:
    if not authorized(request):
        return web.Response(status=401)
    try:
        body = await request.json()
        cmd = build_command(body, load_options())
    except (ValueError, KeyError):
        return web.Response(status=400)

    response = web.StreamResponse(headers={"Content-Type": "application/x-ndjson"})
    await response.prepare(request)
    WORKDIR.mkdir(parents=True, exist_ok=True)
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        cwd=WORKDIR,
        stdin=asyncio.subprocess.DEVNULL,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        limit=16 * 1024 * 1024,
    )
    stderr_task = asyncio.create_task(proc.stderr.read())
    saw_result = False
    try:
        async for line in proc.stdout:
            if b'"type":"result"' in line or b'"type": "result"' in line:
                saw_result = True
            await response.write(line if line.endswith(b"\n") else line + b"\n")
        code = await proc.wait()
        stderr = (await stderr_task).decode(errors="replace")
        if code != 0 and not saw_result:
            _LOGGER.warning("claude exited with %s: %s", code, stderr[-2000:])
            message = stderr.strip().splitlines()[-1] if stderr.strip() else f"claude exited with {code}"
            await response.write(json.dumps({"type": "bridge_error", "message": message}).encode() + b"\n")
    except (ConnectionResetError, asyncio.CancelledError):
        # HA Butler went away (chat cancelled): stop Claude Code too.
        if proc.returncode is None:
            proc.kill()
        raise
    finally:
        if proc.returncode is None:
            proc.kill()
    await response.write_eof()
    return response


# Sign-in without a terminal: we run `claude auth login` in a pseudo-terminal,
# hand its authorization link to HA Butler's setup screen, and type the code
# the browser shows back into it. The person still signs in on claude.ai.

ANSI = re.compile(r"\x1b\[[0-9;?]*[ -/]*[@-~]|\x1b\][^\x07]*\x07")
LOGIN_URL = re.compile(r"https://\S+")
LOGIN_TIMEOUT = 60


class LoginSession:
    """One `claude auth login` waiting for the code from the browser."""

    def __init__(self) -> None:
        self.proc: asyncio.subprocess.Process | None = None
        self.fd: int | None = None
        self.output = ""
        self._changed = asyncio.Event()

    async def start(self) -> str:
        fd, tty = pty.openpty()
        try:
            self.proc = await asyncio.create_subprocess_exec(
                CLAUDE,
                "auth",
                "login",
                stdin=tty,
                stdout=tty,
                stderr=tty,
                start_new_session=True,
                env={**os.environ, "BROWSER": "false"},  # nothing to open inside the add-on
            )
        finally:
            os.close(tty)
        self.fd = fd
        asyncio.get_running_loop().add_reader(fd, self._read)
        url = await self._wait_for(lambda text: _login_url(text), LOGIN_TIMEOUT)
        if not url:
            self.close()
            raise RuntimeError(f"claude auth login printed no link: {self.text[-500:]}")
        return url

    def _read(self) -> None:
        try:
            data = os.read(self.fd, 65536)
        except OSError:
            data = b""
        if not data:
            asyncio.get_running_loop().remove_reader(self.fd)
        self.output += data.decode(errors="replace")
        self._changed.set()

    @property
    def text(self) -> str:
        return ANSI.sub("", self.output).replace("\r", "")

    def exited(self) -> int | None:
        return None if self.proc is None else self.proc.returncode

    async def _wait_for(self, check, timeout: float):
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        while (found := check(self.text)) is None or found is False:
            if self.exited() is not None:
                return check(self.text) or None
            self._changed.clear()
            try:
                await asyncio.wait_for(self._changed.wait(), max(0.1, min(1.0, end - loop.time())))
            except TimeoutError:
                if loop.time() >= end:
                    return None
        return found

    async def send_code(self, code: str) -> None:
        before = len(self.text)
        os.write(self.fd, code.strip().encode() + b"\r")
        done = await self._wait_for(lambda text: True if "success" in text[before:].lower() else None, LOGIN_TIMEOUT)
        if done and self.exited() is None:
            os.write(self.fd, b"\r")  # "press Enter to continue"
            await self._wait_for(lambda _t: True if self.exited() is not None else None, 10)

    def close(self) -> None:
        if self.fd is not None:
            try:
                asyncio.get_running_loop().remove_reader(self.fd)
            except (RuntimeError, ValueError):
                pass
            try:
                os.close(self.fd)
            except OSError:
                pass
        if self.proc is not None and self.proc.returncode is None:
            self.proc.kill()
        self.fd = None


def _login_url(text: str) -> str | None:
    for match in LOGIN_URL.finditer(text):
        url = match.group(0).rstrip(".,)")
        if "oauth" in url or "authorize" in url:
            return url
    return None


async def _auth_status() -> bool:
    proc = await asyncio.create_subprocess_exec(
        CLAUDE, "auth", "status", stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL
    )
    return await asyncio.wait_for(proc.wait(), 30) == 0


async def login_start(request: web.Request) -> web.Response:
    if not authorized(request):
        return web.Response(status=401)
    state = request.app["state"]
    if old := state.get("login"):
        old.close()
    session = LoginSession()
    try:
        url = await session.start()
    except (OSError, RuntimeError) as err:
        _LOGGER.warning("Could not start the Claude sign-in: %s", err)
        return web.json_response({"ok": False, "error": str(err)}, status=502)
    state["login"] = session
    return web.json_response({"ok": True, "url": url})


async def login_code(request: web.Request) -> web.Response:
    if not authorized(request):
        return web.Response(status=401)
    state = request.app["state"]
    session: LoginSession | None = state.get("login")
    try:
        code = str((await request.json())["code"])
    except (ValueError, KeyError):
        return web.Response(status=400)
    if session is None or session.exited() is not None:
        return web.json_response({"ok": False, "error": "no_login"}, status=409)
    try:
        await session.send_code(code)
    finally:
        session.close()
        state["login"] = None
    logged_in = await _auth_status()
    return web.json_response({"ok": logged_in, "logged_in": logged_in})


def _supervisor_token() -> str | None:
    """From the environment, or from s6-overlay's copy of the container environment."""
    if token := os.environ.get("SUPERVISOR_TOKEN"):
        return token
    try:
        return Path("/run/s6/container_environment/SUPERVISOR_TOKEN").read_text().strip() or None
    except OSError:
        return None


async def announce(app: web.Application) -> None:
    """Tell Home Assistant where the bridge is (Supervisor discovery)."""
    supervisor_token = _supervisor_token()
    if not supervisor_token:
        _LOGGER.warning("No SUPERVISOR_TOKEN: cannot announce the bridge to Home Assistant")
        return
    headers = {"Authorization": f"Bearer {supervisor_token}"}
    try:
        async with ClientSession(headers=headers) as http:
            async with http.get(f"{SUPERVISOR}/addons/self/info") as resp:
                hostname = (await resp.json())["data"]["hostname"]
            config = {"host": hostname, "port": PORT, "token": app["token"]}
            async with http.post(f"{SUPERVISOR}/discovery", json={"service": "ha_butler", "config": config}) as resp:
                resp.raise_for_status()
        _LOGGER.info("HA Butler bridge at http://%s:%s (announced to Home Assistant)", hostname, PORT)
    except Exception as err:  # noqa: BLE001 - discovery is a convenience
        _LOGGER.warning("Could not announce to Home Assistant (%s); set it up by hand", err)
    _LOGGER.info("Token for manual setup: %s", app["token"])


HA_CONFIG = Path(os.environ.get("BUTLER_HA_CONFIG", "/homeassistant"))


async def setup_home_assistant(app: web.Application) -> None:
    """Install HA Butler and ha-mcp, then restart Home Assistant once if they are new."""
    if not load_options().get("install_integration", True):
        _LOGGER.info("Automatic install of HA Butler is off in the add-on options")
        return
    if not (HA_CONFIG / "configuration.yaml").exists():
        _LOGGER.warning("Home Assistant's configuration folder is not mounted: install HA Butler from HACS")
        return
    supervisor_token = _supervisor_token()
    headers = {"Authorization": f"Bearer {supervisor_token}"} if supervisor_token else {}
    ha_version = None
    try:
        async with ClientSession(headers=headers) as http:
            async with http.get(f"{SUPERVISOR}/core/info") as resp:
                ha_version = (await resp.json())["data"]["version"]
    except Exception as err:  # noqa: BLE001 - only used to skip ha-mcp on old versions
        _LOGGER.warning("Could not read the Home Assistant version (%s)", err)
    try:
        needs_restart = await installer.install(HA_CONFIG, ha_version)
    except Exception as err:  # noqa: BLE001 - the bridge keeps working without it
        _LOGGER.error("Could not install HA Butler into Home Assistant: %s", err)
        return
    if not needs_restart:
        return
    _LOGGER.info("Restarting Home Assistant once to load HA Butler")
    try:
        async with ClientSession(headers=headers) as http:
            async with http.post(f"{SUPERVISOR}/core/restart") as resp:
                resp.raise_for_status()
    except Exception as err:  # noqa: BLE001
        _LOGGER.error("Could not restart Home Assistant (%s): restart it from Settings > System", err)


async def start_background(app: web.Application) -> None:
    await announce(app)
    app["setup_task"] = asyncio.create_task(setup_home_assistant(app))


def make_app(token: str) -> web.Application:
    app = web.Application()
    app["token"] = token
    app.router.add_get("/health", health)
    app.router.add_post("/chat", chat)
    app.router.add_post("/login/start", login_start)
    app.router.add_post("/login/code", login_code)
    app["state"] = {"login": None}
    return app


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    app = make_app(load_token())
    app.on_startup.append(start_background)
    _LOGGER.info("HA Butler bridge listening on port %s", PORT)
    web.run_app(app, host="0.0.0.0", port=PORT, print=None)


if __name__ == "__main__":
    sys.exit(main())
