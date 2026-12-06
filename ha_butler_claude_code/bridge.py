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
import secrets
import sys

from aiohttp import ClientSession, web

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


async def announce(app: web.Application) -> None:
    """Tell Home Assistant where the bridge is (Supervisor discovery)."""
    supervisor_token = os.environ.get("SUPERVISOR_TOKEN")
    if not supervisor_token:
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


def make_app(token: str) -> web.Application:
    app = web.Application()
    app["token"] = token
    app.router.add_get("/health", health)
    app.router.add_post("/chat", chat)
    return app


def main() -> None:
    DATA.mkdir(parents=True, exist_ok=True)
    app = make_app(load_token())
    app.on_startup.append(announce)
    web.run_app(app, host="0.0.0.0", port=PORT, print=None)


if __name__ == "__main__":
    sys.exit(main())
