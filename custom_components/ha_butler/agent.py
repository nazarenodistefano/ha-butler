"""The Butler agent: model + tools loop, with approval before any change."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
import logging
from typing import Any
import uuid

from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError

from .actions import describe
from .const import APPROVAL_TIMEOUT_SECONDS, MAX_TOOL_ROUNDS
from .policy import effective_tool, is_device_control, needs_approval
from .providers import ProviderError
from .tools import Toolbox, async_get_toolbox

_LOGGER = logging.getLogger(__name__)

Emit = Callable[[dict[str, Any]], None]

TRANSCRIPT_LIMIT = 300

SYSTEM_PROMPT = """Sei HA Butler, l'assistente integrato in Home Assistant.
Aiuti l'utente a capire e gestire la sua casa: leggere sensori e stati, \
aggiungere integrazioni e dispositivi, creare e modificare automazioni, \
script, scene, helper e dashboard.

Regole:
- Rispondi nella lingua dell'utente, in modo breve e chiaro.
- Prima di modificare qualcosa, leggi lo stato attuale con gli strumenti di lettura.
- I comandi ai dispositivi (accendi, spegni, regola luci, clima, tapparelle) \
partono subito e l'utente ne vede il resoconto: non chiedere conferma in chat.
- Ogni modifica viene mostrata all'utente, che la approva o la rifiuta. \
Se la rifiuta, chiedi cosa vuole cambiare; non riprovare la stessa modifica.
- Usa gli strumenti nativi di Home Assistant (helper, condizioni, trigger) \
prima dei template Jinja.
- Per aggiungere un dispositivo, guida l'utente nei passi fisici \
(accoppiamento, codici) che non puoi fare tu.
"""

NO_HA_MCP_NOTE = """
Nota: l'integrazione ha-mcp non è installata, quindi puoi solo leggere \
gli stati e comandare i dispositivi. Se l'utente chiede automazioni, \
dashboard o configurazione, spiega che serve installare ha-mcp."""


class ApprovalRegistry:
    """Pending approvals shared by all sessions, answered from the panel."""

    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future[bool]] = {}

    def create(self) -> tuple[str, asyncio.Future[bool]]:
        request_id = uuid.uuid4().hex
        future: asyncio.Future[bool] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        return request_id, future

    def answer(self, request_id: str, approved: bool) -> bool:
        future = self._pending.pop(request_id, None)
        if future is None or future.done():
            return False
        future.set_result(approved)
        return True

    def discard(self, request_id: str) -> None:
        self._pending.pop(request_id, None)


class ButlerSession:
    """One chat conversation."""

    def __init__(
        self,
        hass: HomeAssistant,
        provider: Any,
        approvals: ApprovalRegistry,
        *,
        user_id: str | None,
        confirm_device_control: bool,
    ) -> None:
        self.id = uuid.uuid4().hex
        self.hass = hass
        self.provider = provider
        self.approvals = approvals
        self.user_id = user_id
        self.confirm_device_control = confirm_device_control
        self._lock = asyncio.Lock()
        # Set while a message is being handled (used by the MCP endpoint).
        self._toolbox: Toolbox | None = None
        self._emit: Emit | None = None
        # What the panel shows, kept here so the chat survives a page change.
        self.transcript: list[dict[str, Any]] = []
        self.busy = False
        self._listeners: set[Emit] = set()

    def listen(self, listener: Emit) -> Callable[[], None]:
        """Receive the events of this conversation until the returned call."""
        self._listeners.add(listener)
        return lambda: self._listeners.discard(listener)

    def publish(self, event: dict[str, Any]) -> None:
        """Record an event in the transcript and pass it to every open panel."""
        if event.get("type") != "done":
            self.transcript.append(event)
            del self.transcript[:-TRANSCRIPT_LIMIT]
        for listener in list(self._listeners):
            listener(event)

    def begin(self, text: str) -> None:
        """Record the user's message before the run starts (not sent to listeners)."""
        self.transcript.append({"type": "user", "text": text})
        self.busy = True

    async def async_run_message(self, text: str) -> None:
        """Handle a message from the panel; it keeps running if the panel closes."""
        self.busy = True
        try:
            await self.async_send(text, self.publish)
        finally:
            self.busy = False

    async def async_send(self, text: str, emit: Emit) -> None:
        """Handle one user message, streaming events to the panel."""
        async with self._lock:
            self._emit = emit
            try:
                await self._run(text, emit)
            except (ProviderError, HomeAssistantError) as err:
                emit({"type": "error", "message": str(err)})
            except Exception:  # noqa: BLE001 - never leave the panel hanging
                _LOGGER.exception("Butler conversation failed")
                emit({"type": "error", "message": "Errore inatteso, vedi i log di Home Assistant"})
            finally:
                self._toolbox = None
                self._emit = None
            self.busy = False
            emit({"type": "done", "session_id": self.id})

    async def _run(self, text: str, emit: Emit) -> None:
        # The tool list can change (ha-mcp updates, settings), so fetch it per message.
        toolbox = await async_get_toolbox(self.hass, self.user_id)
        self._toolbox = toolbox
        system = SYSTEM_PROMPT + ("" if toolbox.using_ha_mcp else NO_HA_MCP_NOTE)
        system += "\n\n" + toolbox.prompt

        if getattr(self.provider, "runs_own_loop", False):
            # Claude Code drives the loop and calls tools through our MCP endpoint.
            await self.provider.async_run(self, text, system, emit)
            return

        specs = toolbox.specs()

        self.provider.add_user(text)
        for _ in range(MAX_TOOL_ROUNDS):
            result = await self.provider.step(system, specs)
            if result.text:
                emit({"type": "text", "text": result.text})
            if result.refused:
                emit({"type": "error", "message": "Il modello ha rifiutato la richiesta"})
                return
            if not result.tool_calls:
                return
            outputs = [await self._call(toolbox, call.id, call.name, call.args, emit) for call in result.tool_calls]
            self.provider.add_tool_results(outputs)
        emit({"type": "error", "message": "Troppi passaggi: interrotto per sicurezza"})

    async def async_tool_specs(self) -> list:
        """Tools for the MCP endpoint (only while a message is being handled)."""
        return self._toolbox.specs() if self._toolbox else []

    async def async_external_call(self, name: str, args: dict[str, Any]) -> tuple[str, bool]:
        """A tool call coming from Claude Code, with the same approval rules."""
        if self._toolbox is None or self._emit is None:
            return '{"error": "Nessuna richiesta in corso"}', True
        _, content, is_error = await self._call(self._toolbox, "", name, args, self._emit)
        return content, is_error

    async def _call(
        self, toolbox: Toolbox, call_id: str, name: str, args: dict[str, Any], emit: Emit
    ) -> tuple[str, str, bool]:
        shown_name, shown_args = effective_tool(name, args)
        asked = needs_approval(
            name,
            args,
            read_only_hint=toolbox.read_only_hint(name),
            confirm_device_control=self.confirm_device_control,
        )
        if asked:
            request_id, future = self.approvals.create()
            emit({"type": "approval_request", "request_id": request_id, "tool": shown_name, "args": shown_args})
            try:
                approved = await asyncio.wait_for(future, APPROVAL_TIMEOUT_SECONDS)
            except TimeoutError:
                self.approvals.discard(request_id)
                approved = False
            emit({"type": "approval_result", "request_id": request_id, "approved": approved})
            if not approved:
                return call_id, '{"result": "L\'utente ha rifiutato questa modifica."}', False

        emit({"type": "tool", "tool": shown_name})
        content, is_error = await toolbox.call(name, args)
        if not asked and is_device_control(shown_name, shown_args):
            # Ran without a prompt: list it in the summary of what Butler did.
            for line in describe(self.hass, shown_name, shown_args):
                emit({"type": "action", "text": line, "ok": not is_error})
        return call_id, content, is_error
