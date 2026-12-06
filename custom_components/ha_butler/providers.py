"""AI providers: Claude (Anthropic) and OpenAI, behind one small interface.

Each provider keeps its conversation in its own native format, so nothing
is lost between turns (Claude's thinking blocks must be sent back as is).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from functools import partial
import json
import logging
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.httpx_client import get_async_client

from .const import (
    ANTHROPIC_FALLBACK_BETA,
    ANTHROPIC_FALLBACK_MODELS,
    PROVIDER_ANTHROPIC,
    PROVIDER_LOCAL,
    PROVIDER_OPENAI,
)

_LOGGER = logging.getLogger(__name__)

MAX_TOKENS = 16000


@dataclass
class ToolCall:
    """A tool call requested by the model."""

    id: str
    name: str
    args: dict[str, Any]


@dataclass
class ToolSpec:
    """A tool offered to the model, already converted to JSON Schema."""

    name: str
    description: str
    schema: dict[str, Any]


@dataclass
class StepResult:
    """One model turn."""

    text: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
    refused: bool = False


class ProviderError(Exception):
    """The provider could not answer."""


class Provider:
    """Common interface."""

    def __init__(self, client: Any, model: str) -> None:
        self.client = client
        self.model = model
        self.history: list[dict[str, Any]] = []

    def add_user(self, text: str) -> None:
        raise NotImplementedError

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        """Results as (call id, JSON text, is_error), all in one turn."""
        raise NotImplementedError

    async def step(self, system: str, tools: list[ToolSpec]) -> StepResult:
        raise NotImplementedError


class AnthropicProvider(Provider):
    """Claude through the Messages API, manual tool loop (we gate each call)."""

    def add_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        self.history.append(
            {
                "role": "user",
                "content": [
                    {
                        "type": "tool_result",
                        "tool_use_id": call_id,
                        "content": content,
                        "is_error": is_error,
                    }
                    for call_id, content, is_error in results
                ],
            }
        )

    async def step(self, system: str, tools: list[ToolSpec]) -> StepResult:
        import anthropic  # noqa: PLC0415

        kwargs: dict[str, Any] = {
            "model": self.model,
            "max_tokens": MAX_TOKENS,
            "system": system,
            "messages": self.history,
            "tools": [{"name": t.name, "description": t.description, "input_schema": t.schema} for t in tools],
        }
        if self.model.startswith(ANTHROPIC_FALLBACK_MODELS):
            # On a policy decline the API retries on a fallback model itself.
            kwargs["extra_headers"] = {"anthropic-beta": ANTHROPIC_FALLBACK_BETA}
            kwargs["extra_body"] = {"fallbacks": "default"}
        try:
            response = await self.client.messages.create(**kwargs)
        except anthropic.AuthenticationError as err:
            raise ProviderError("API key Anthropic non valida") from err
        except anthropic.RateLimitError as err:
            raise ProviderError("Limite di richieste Anthropic raggiunto, riprova tra poco") from err
        except anthropic.APIStatusError as err:
            raise ProviderError(f"Errore Anthropic {err.status_code}: {err.message}") from err
        except anthropic.APIConnectionError as err:
            raise ProviderError("Impossibile contattare Anthropic") from err

        # Send every block back unchanged (thinking blocks included).
        self.history.append(
            {
                "role": "assistant",
                "content": [b.model_dump(exclude_none=True) for b in response.content],
            }
        )
        result = StepResult(refused=response.stop_reason == "refusal")
        texts = []
        for block in response.content:
            if block.type == "text":
                texts.append(block.text)
            elif block.type == "tool_use":
                args = block.input if isinstance(block.input, dict) else {}
                result.tool_calls.append(ToolCall(block.id, block.name, args))
        result.text = "\n".join(texts)
        return result


class OpenAIProvider(Provider):
    """OpenAI through Chat Completions with function calling."""

    def add_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        for call_id, content, _is_error in results:
            self.history.append({"role": "tool", "tool_call_id": call_id, "content": content})

    async def step(self, system: str, tools: list[ToolSpec]) -> StepResult:
        import openai  # noqa: PLC0415

        try:
            response = await self.client.chat.completions.create(
                model=self.model,
                messages=[{"role": "system", "content": system}, *self.history],
                tools=[
                    {
                        "type": "function",
                        "function": {
                            "name": t.name,
                            "description": t.description,
                            "parameters": t.schema,
                        },
                    }
                    for t in tools
                ],
            )
        except openai.AuthenticationError as err:
            raise ProviderError("API key OpenAI non valida") from err
        except openai.RateLimitError as err:
            raise ProviderError("Limite di richieste OpenAI raggiunto, riprova tra poco") from err
        except openai.APIStatusError as err:
            raise ProviderError(f"Errore OpenAI {err.status_code}: {err.message}") from err
        except openai.APIConnectionError as err:
            raise ProviderError("Impossibile contattare OpenAI") from err

        message = response.choices[0].message
        self.history.append(message.model_dump(exclude_none=True))
        result = StepResult(text=message.content or "", refused=bool(message.refusal))
        for call in message.tool_calls or []:
            try:
                args = json.loads(call.function.arguments or "{}")
            except json.JSONDecodeError:
                args = {}
            result.tool_calls.append(ToolCall(call.id, call.function.name, args))
        return result


async def async_create_client(
    hass: HomeAssistant, provider: str, api_key: str | None, base_url: str | None = None
) -> Any:
    """Create the SDK client off the event loop (it loads SSL certificates)."""
    if provider == PROVIDER_ANTHROPIC:
        import anthropic  # noqa: PLC0415

        return await hass.async_add_executor_job(
            partial(anthropic.AsyncAnthropic, api_key=api_key, http_client=get_async_client(hass))
        )
    if provider in (PROVIDER_OPENAI, PROVIDER_LOCAL):
        import openai  # noqa: PLC0415

        return await hass.async_add_executor_job(
            partial(
                openai.AsyncOpenAI,
                # Ollama and most local servers accept any key.
                api_key=api_key or "local",
                base_url=base_url or None,
                http_client=get_async_client(hass, verify_ssl=provider != PROVIDER_LOCAL),
            )
        )
    raise ValueError(f"Unknown provider {provider}")


async def async_list_models(client: Any, provider: str) -> list[str]:
    """Model ids available to this key; also validates the key."""
    if provider == PROVIDER_ANTHROPIC:
        page = await client.models.list(limit=100)
        return [m.id for m in page.data]
    page = await client.models.list()
    ids = sorted(m.id for m in page.data)
    if provider == PROVIDER_OPENAI:
        return [i for i in ids if i.startswith(("gpt", "o"))]
    return ids


def create_provider(provider: str, client: Any, model: str) -> Provider:
    """Build an empty conversation for an API-based provider."""
    if provider == PROVIDER_ANTHROPIC:
        return AnthropicProvider(client, model)
    return OpenAIProvider(client, model)
