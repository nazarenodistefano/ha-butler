"""Use the person's ChatGPT plan through "Sign in with ChatGPT".

Follows OpenAI's guide for open-source, locally hosted apps
(developers.openai.com/siwc/token-sharing-open-source): OAuth with PKCE and a
loopback redirect, dynamic client registration, Responses API with the OAuth
access token, store=false and stream=true.

Home Assistant usually runs on another machine than the browser, so nothing
listens on the loopback address: after signing in, the browser lands on an
address that does not load, and the person pastes that address back into
Home Assistant. Tokens are kept in Home Assistant's private storage, never in
logs.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
import logging
import secrets
import time
from typing import Any
from urllib.parse import parse_qs, urlencode, urlparse
import uuid

import aiohttp
import jwt

from homeassistant.core import HomeAssistant
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.httpx_client import get_async_client
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .providers import Provider, ProviderError, StepResult, ToolCall, ToolSpec

_LOGGER = logging.getLogger(__name__)

ISSUER = "https://auth.openai.com"
AUTHORIZE_URL = f"{ISSUER}/api/accounts/authorize"
TOKEN_URL = f"{ISSUER}/api/accounts/oauth/token"
OPENID_CONFIG_URL = f"{ISSUER}/.well-known/openid-configuration"
RESOURCE = "https://api.openai.com/v1"
MODELS_URL = f"{RESOURCE}/models"
SCOPE = "openid profile email offline_access resource.invoke chatgpt.tokens.use.direct"
PLAN_SCOPE = "chatgpt.tokens.use.direct"
REDIRECT_URI = "http://127.0.0.1:1455/auth/callback"
REGISTRATION_CLIENT_ID = "dynamic_agent_client"
AGENT_NAME = "HA Butler"
MANAGE_USAGE_URL = "https://chatgpt.com/"
USAGE_LIMIT_CODES = ("subscription_sharing_usage_limit_exceeded", "subscription_sharing_usage_unavailable")
REFRESH_MARGIN_SECONDS = 300
STORAGE_VERSION = 1


class ChatGPTAuthError(Exception):
    """Sign-in failed; the message is shown to the person."""


def new_host_id() -> str:
    """A stable, opaque host identifier, created once per Home Assistant."""
    return f"urn:uuid:{uuid.uuid4()}"


def new_pkce() -> tuple[str, str]:
    """Return (verifier, S256 challenge)."""
    verifier = secrets.token_urlsafe(64)
    digest = hashlib.sha256(verifier.encode()).digest()
    return verifier, base64.urlsafe_b64encode(digest).rstrip(b"=").decode()


def build_authorize_url(*, host_id: str, state: str, nonce: str, challenge: str, client_id: str | None = None) -> str:
    """The address the person opens to continue with ChatGPT."""
    params = {
        "client_id": client_id or REGISTRATION_CLIENT_ID,
        "ext_agent_host_id": host_id,
        "response_type": "code",
        "redirect_uri": REDIRECT_URI,
        "scope": SCOPE,
        "resource": RESOURCE,
        "state": state,
        "nonce": nonce,
        "code_challenge_method": "S256",
        "code_challenge": challenge,
    }
    if client_id is None:
        params["agent_name_hint"] = AGENT_NAME
    return f"{AUTHORIZE_URL}?{urlencode(params)}"


def parse_callback(url: str, expected_state: str, known_client_id: str | None = None) -> tuple[str, str]:
    """Read (code, client_id) from the address the browser landed on."""
    query = parse_qs(urlparse(url.strip()).query)

    def one(name: str) -> str | None:
        values = query.get(name)
        return values[0] if values else None

    if one("state") != expected_state:
        raise ChatGPTAuthError("bad_state")
    if one("error"):
        raise ChatGPTAuthError("access_denied" if one("error") == "access_denied" else "auth_failed")
    code = one("code")
    if not code:
        raise ChatGPTAuthError("bad_callback")
    client_id = one("client_id")
    if known_client_id:
        if client_id and client_id != known_client_id:
            raise ChatGPTAuthError("auth_failed")
        client_id = known_client_id
    if not client_id or client_id == REGISTRATION_CLIENT_ID:
        raise ChatGPTAuthError("bad_callback")
    return code, client_id


async def _post_token(session: aiohttp.ClientSession, data: dict[str, str]) -> dict[str, Any]:
    async with session.post(TOKEN_URL, data=data, timeout=aiohttp.ClientTimeout(total=30)) as resp:
        body = await resp.json(content_type=None)
        if resp.status != 200:
            error = body.get("error") if isinstance(body, dict) else None
            _LOGGER.debug("ChatGPT token endpoint returned %s (%s)", resp.status, error)
            raise ChatGPTAuthError("invalid_grant" if error == "invalid_grant" else "auth_failed")
        return body


async def async_validate_id_token(
    session: aiohttp.ClientSession, id_token: str, client_id: str, nonce: str | None
) -> dict[str, Any]:
    """Verify signature, issuer, audience, expiry and nonce."""
    async with session.get(OPENID_CONFIG_URL) as resp:
        jwks_uri = (await resp.json())["jwks_uri"]
    async with session.get(jwks_uri) as resp:
        jwks = await resp.json()
    kid = jwt.get_unverified_header(id_token).get("kid")
    key = next((k for k in jwks.get("keys", []) if k.get("kid") == kid), None)
    if key is None:
        raise ChatGPTAuthError("auth_failed")
    try:
        claims = jwt.decode(
            id_token,
            jwt.PyJWK(key).key,
            algorithms=[key.get("alg", "RS256")],
            audience=client_id,
            issuer=ISSUER,
        )
    except jwt.PyJWTError as err:
        raise ChatGPTAuthError("auth_failed") from err
    if nonce is not None and claims.get("nonce") != nonce:
        raise ChatGPTAuthError("auth_failed")
    return claims


def _record(tokens: dict[str, Any], *, client_id: str, host_id: str, claims: dict[str, Any]) -> dict[str, Any]:
    return {
        "issuer": ISSUER,
        "subject": claims.get("sub"),
        "email": claims.get("email"),
        "client_id": client_id,
        "host_id": host_id,
        "id_token": tokens.get("id_token"),
        "access_token": tokens["access_token"],
        "refresh_token": tokens.get("refresh_token"),
        "token_type": tokens.get("token_type", "Bearer"),
        "expires_at": time.time() + float(tokens.get("expires_in", 3600)),
        "scope": tokens.get("scope", ""),
        "saved_at": time.time(),
    }


def _store(hass: HomeAssistant, host_id: str) -> Store:
    key = hashlib.sha256(host_id.encode()).hexdigest()[:16]
    return Store(hass, STORAGE_VERSION, f"{DOMAIN}.chatgpt.{key}", private=True, atomic_writes=True)


async def async_finish_sign_in(
    hass: HomeAssistant, *, host_id: str, callback_url: str, state: str, nonce: str, verifier: str
) -> dict[str, Any]:
    """Exchange the code, check the token, save it. Returns the saved record."""
    code, client_id = parse_callback(callback_url, state)
    session = async_get_clientsession(hass)
    tokens = await _post_token(
        session,
        {
            "grant_type": "authorization_code",
            "client_id": client_id,
            "code": code,
            "code_verifier": verifier,
            "redirect_uri": REDIRECT_URI,
            "resource": RESOURCE,
        },
    )
    if PLAN_SCOPE not in tokens.get("scope", "").split():
        raise ChatGPTAuthError("no_plan_access")
    claims = await async_validate_id_token(session, tokens["id_token"], client_id, nonce)
    record = _record(tokens, client_id=client_id, host_id=host_id, claims=claims)
    await _store(hass, host_id).async_save(record)
    return record


async def async_list_plan_models(hass: HomeAssistant, access_token: str) -> list[str]:
    """Models the signed-in plan can use (slugs with visibility "list")."""
    session = async_get_clientsession(hass)
    async with session.get(MODELS_URL, headers={"Authorization": f"Bearer {access_token}"}) as resp:
        body = await resp.json(content_type=None)
    models = body.get("models") or body.get("data") or []
    return [m.get("slug") or m.get("id") for m in models if m.get("visibility", "list") == "list"]


class ChatGPTAuth:
    """Keeps a fresh access token; refreshes are serialized and saved."""

    def __init__(self, hass: HomeAssistant, host_id: str) -> None:
        self.hass = hass
        self.host_id = host_id
        self._store = _store(hass, host_id)
        self._record: dict[str, Any] | None = None
        self._lock = asyncio.Lock()

    async def async_access_token(self) -> str:
        async with self._lock:
            if self._record is None:
                self._record = await self._store.async_load()
            if not self._record:
                raise ProviderError("Accesso a ChatGPT scaduto: ricollega l'account da Impostazioni")
            if self._record["expires_at"] - time.time() < REFRESH_MARGIN_SECONDS:
                await self._async_refresh()
            return self._record["access_token"]

    async def _async_refresh(self) -> None:
        record = self._record
        assert record is not None
        try:
            tokens = await _post_token(
                async_get_clientsession(self.hass),
                {
                    "grant_type": "refresh_token",
                    "client_id": record["client_id"],
                    "refresh_token": record["refresh_token"],
                    "resource": RESOURCE,
                },
            )
        except (ChatGPTAuthError, aiohttp.ClientError) as err:
            raise ProviderError("Accesso a ChatGPT scaduto: ricollega l'account da Impostazioni") from err
        # Refresh tokens rotate: replace everything together.
        record.update(
            access_token=tokens["access_token"],
            refresh_token=tokens.get("refresh_token", record["refresh_token"]),
            expires_at=time.time() + float(tokens.get("expires_in", 3600)),
            scope=tokens.get("scope", record["scope"]),
            saved_at=time.time(),
        )
        await self._store.async_save(record)

    async def async_sign_out(self) -> None:
        """Revoke the refresh token and forget the credentials."""
        record = self._record or await self._store.async_load()
        if record and record.get("refresh_token"):
            session = async_get_clientsession(self.hass)
            try:
                async with session.get(OPENID_CONFIG_URL) as resp:
                    revoke_url = (await resp.json())["revocation_endpoint"]
                await session.post(
                    revoke_url,
                    data={
                        "token": record["refresh_token"],
                        "token_type_hint": "refresh_token",
                        "client_id": record["client_id"],
                    },
                )
            except (aiohttp.ClientError, KeyError):
                _LOGGER.warning("Could not confirm ChatGPT sign-out; disconnect the app in ChatGPT settings")
        await self._store.async_remove()
        self._record = None


def _clean_output_item(item: dict[str, Any]) -> dict[str, Any] | None:
    """Prepare a response item to be sent back with store=false."""
    if item.get("type") == "reasoning":
        return None  # not stored server-side, cannot be referenced again
    item.pop("id", None)
    return item


class ChatGPTProvider(Provider):
    """Responses API on the person's ChatGPT plan."""

    def __init__(self, hass: HomeAssistant, auth: ChatGPTAuth, model: str) -> None:
        super().__init__(None, model)
        self.hass = hass
        self.auth = auth
        self._client_token: str | None = None

    async def _client(self) -> Any:
        import openai  # noqa: PLC0415

        token = await self.auth.async_access_token()
        if self.client is None or token != self._client_token:
            self.client = await self.hass.async_add_executor_job(
                lambda: openai.AsyncOpenAI(
                    api_key=token, base_url=RESOURCE, max_retries=0, http_client=get_async_client(self.hass)
                )
            )
            self._client_token = token
        return self.client

    def add_user(self, text: str) -> None:
        self.history.append({"role": "user", "content": text})

    def add_tool_results(self, results: list[tuple[str, str, bool]]) -> None:
        for call_id, content, _ in results:
            self.history.append({"type": "function_call_output", "call_id": call_id, "output": content})

    async def step(self, system: str, tools: list[ToolSpec]) -> StepResult:
        import openai  # noqa: PLC0415

        client = await self._client()
        final = None
        try:
            stream = await client.responses.create(
                model=self.model,
                instructions=system,
                input=self.history,
                tools=[
                    {
                        "type": "function",
                        "name": t.name,
                        "description": t.description,
                        "parameters": t.schema,
                        "strict": False,
                    }
                    for t in tools
                ],
                store=False,
                stream=True,
            )
            async for event in stream:
                if event.type == "response.completed":
                    final = event.response
                elif event.type in ("response.failed", "response.incomplete"):
                    raise ProviderError(_failure_message(event.response))
                elif event.type == "error":
                    raise ProviderError(_failure_message(event))
        except openai.AuthenticationError as err:
            raise ProviderError("Accesso a ChatGPT scaduto: ricollega l'account da Impostazioni") from err
        except openai.APIStatusError as err:
            raise ProviderError(_failure_message(err.body)) from err
        except openai.APIConnectionError as err:
            raise ProviderError("Impossibile contattare ChatGPT") from err
        if final is None:
            raise ProviderError("Risposta di ChatGPT interrotta, riprova")

        result = StepResult()
        texts = []
        for item in final.output:
            data = item.model_dump(exclude_none=True)
            if data.get("type") == "message":
                texts.extend(c.get("text", "") for c in data.get("content", []) if c.get("type") == "output_text")
                result.refused = result.refused or any(c.get("type") == "refusal" for c in data.get("content", []))
            elif data.get("type") == "function_call":
                try:
                    args = json.loads(data.get("arguments") or "{}")
                except json.JSONDecodeError:
                    args = {}
                result.tool_calls.append(ToolCall(data["call_id"], data["name"], args))
            cleaned = _clean_output_item(data)
            if cleaned is not None:
                self.history.append(cleaned)
        result.text = "\n".join(t for t in texts if t)
        return result


def _failure_message(source: Any) -> str:
    """Readable error, with the usage-limit case spelled out."""
    text = json.dumps(source, default=lambda o: getattr(o, "__dict__", str(o)))
    if any(code in text for code in USAGE_LIMIT_CODES):
        return (
            "Hai raggiunto il limite di utilizzo del tuo piano ChatGPT per questa app. "
            f"Gestisci l'utilizzo nelle impostazioni di ChatGPT: {MANAGE_USAGE_URL}"
        )
    return "ChatGPT non ha completato la risposta, riprova"
