"""Config flow: pick how Butler talks to an AI, then the model."""

from __future__ import annotations

import secrets
from typing import Any

import probatio as vol

from homeassistant import config_entries
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.hassio import is_hassio
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .chatgpt import (
    ChatGPTAuthError,
    async_finish_sign_in,
    async_list_plan_models,
    build_authorize_url,
    new_host_id,
    new_pkce,
)
from .claude_code import async_check_bridge, async_login_code, async_login_start
from .const import (
    ADDON_REPOSITORY_LINK,
    CONF_ACCOUNT,
    CONF_API_KEY,
    CONF_BASE_URL,
    CONF_BRIDGE_TOKEN,
    CONF_BRIDGE_URL,
    CONF_CALLBACK_URL,
    CONF_CLIENT_ID,
    CONF_CONFIRM_DEVICE_CONTROL,
    CONF_HOST_ID,
    CONF_LOGIN_CODE,
    CONF_MODEL,
    CONF_PROVIDER,
    DEFAULT_LOCAL_URL,
    DEFAULT_MODELS,
    DOMAIN,
    PROVIDER_ANTHROPIC,
    PROVIDER_CHATGPT,
    PROVIDER_CLAUDE_CODE,
    PROVIDER_LOCAL,
    PROVIDER_OPENAI,
    PROVIDERS,
)
from .providers import async_create_client, async_list_models

TITLES = {
    PROVIDER_CLAUDE_CODE: "HA Butler (abbonamento Claude)",
    PROVIDER_CHATGPT: "HA Butler (piano ChatGPT)",
    PROVIDER_ANTHROPIC: "HA Butler (Claude API)",
    PROVIDER_OPENAI: "HA Butler (OpenAI API)",
    PROVIDER_LOCAL: "HA Butler (modello locale)",
}
CLAUDE_CODE_MODELS = ["", "opus", "sonnet", "haiku"]
PASSWORD = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _default_model(provider: str, models: list[str]) -> str:
    preferred = DEFAULT_MODELS.get(provider)
    if preferred and (not models or preferred in models):
        return preferred
    return models[0] if models else ""


class ButlerConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up HA Butler."""

    VERSION = 1

    def __init__(self) -> None:
        self._data: dict[str, Any] = {}
        self._models: list[str] = []
        self._oauth: dict[str, str] = {}

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        if user_input is not None:
            self._data = {CONF_PROVIDER: user_input[CONF_PROVIDER]}
            step = {
                PROVIDER_ANTHROPIC: self.async_step_api_key,
                PROVIDER_OPENAI: self.async_step_api_key,
                PROVIDER_LOCAL: self.async_step_local,
                PROVIDER_CHATGPT: self.async_step_chatgpt,
                PROVIDER_CLAUDE_CODE: self.async_step_claude_code,
            }[user_input[CONF_PROVIDER]]
            return await step()
        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROVIDER, default=PROVIDER_CLAUDE_CODE): SelectSelector(
                        SelectSelectorConfig(
                            options=PROVIDERS, translation_key="provider", mode=SelectSelectorMode.LIST
                        )
                    )
                }
            ),
        )

    # API key: Claude or OpenAI

    async def async_step_api_key(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            provider = self._data[CONF_PROVIDER]
            try:
                client = await async_create_client(self.hass, provider, user_input[CONF_API_KEY])
                self._models = await async_list_models(client, provider)
            except Exception:  # noqa: BLE001 - any failure means the key does not work
                errors["base"] = "invalid_auth"
            else:
                self._data.update(user_input)
                return await self.async_step_model()
        return self.async_show_form(
            step_id="api_key", data_schema=vol.Schema({vol.Required(CONF_API_KEY): PASSWORD}), errors=errors
        )

    # Ollama, LM Studio, llama.cpp, vLLM... (OpenAI-compatible)

    async def async_step_local(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                client = await async_create_client(
                    self.hass, PROVIDER_LOCAL, user_input.get(CONF_API_KEY), user_input[CONF_BASE_URL]
                )
                self._models = await async_list_models(client, PROVIDER_LOCAL)
            except Exception:  # noqa: BLE001
                errors["base"] = "cannot_connect"
            else:
                self._data.update(user_input)
                return await self.async_step_model()
        return self.async_show_form(
            step_id="local",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_BASE_URL, default=DEFAULT_LOCAL_URL): str,
                    vol.Optional(CONF_API_KEY): PASSWORD,
                }
            ),
            errors=errors,
        )

    # Sign in with ChatGPT (plan usage)

    async def async_step_chatgpt(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if not self._oauth:
            verifier, challenge = new_pkce()
            self._oauth = {
                "host_id": new_host_id(),
                "state": secrets.token_urlsafe(24),
                "nonce": secrets.token_urlsafe(24),
                "verifier": verifier,
                "challenge": challenge,
            }
        if user_input is not None:
            try:
                record = await async_finish_sign_in(
                    self.hass,
                    host_id=self._oauth["host_id"],
                    callback_url=user_input[CONF_CALLBACK_URL],
                    state=self._oauth["state"],
                    nonce=self._oauth["nonce"],
                    verifier=self._oauth["verifier"],
                )
                self._models = await async_list_plan_models(self.hass, record["access_token"])
            except ChatGPTAuthError as err:
                errors["base"] = str(err)
                if str(err) in ("invalid_grant", "bad_state"):
                    self._oauth = {}  # start over with a fresh link
            except Exception:  # noqa: BLE001
                errors["base"] = "auth_failed"
            else:
                self._data.update(
                    {
                        CONF_HOST_ID: record["host_id"],
                        CONF_CLIENT_ID: record["client_id"],
                        CONF_ACCOUNT: record["email"],
                    }
                )
                return await self.async_step_model()
            if not self._oauth:
                return await self.async_step_chatgpt()
        url = build_authorize_url(
            host_id=self._oauth["host_id"],
            state=self._oauth["state"],
            nonce=self._oauth["nonce"],
            challenge=self._oauth["challenge"],
        )
        return self.async_show_form(
            step_id="chatgpt",
            data_schema=vol.Schema({vol.Required(CONF_CALLBACK_URL): str}),
            description_placeholders={"auth_url": url},
            errors=errors,
        )

    # Claude subscription through the Claude Code add-on

    async def async_step_hassio(self, discovery_info: Any) -> ConfigFlowResult:
        """The add-on announced itself through the Supervisor."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()
        config = discovery_info.config
        self._data = {
            CONF_PROVIDER: PROVIDER_CLAUDE_CODE,
            CONF_BRIDGE_URL: f"http://{config['host']}:{config['port']}",
            CONF_BRIDGE_TOKEN: config["token"],
        }
        return await self.async_step_claude_code()

    async def async_step_claude_code(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Confirm the add-on the Supervisor found; it fills in address and token itself."""
        if CONF_BRIDGE_URL not in self._data:
            # Started by hand: the add-on has not announced itself (yet).
            if any(
                flow["context"].get("source") == config_entries.SOURCE_HASSIO
                for flow in self._async_in_progress(include_uninitialized=True)
            ):
                return self.async_abort(reason="claude_code_discovered")
            if not is_hassio(self.hass):
                return self.async_abort(reason="claude_code_needs_supervisor")
            return self.async_abort(
                reason="claude_code_addon_needed",
                description_placeholders={"repository_link": ADDON_REPOSITORY_LINK},
            )

        try:
            health = await async_check_bridge(self.hass, self._data[CONF_BRIDGE_URL], self._data[CONF_BRIDGE_TOKEN])
        except Exception:  # noqa: BLE001
            return self.async_abort(reason="claude_code_unreachable")
        if health.get("logged_in"):
            self._models = CLAUDE_CODE_MODELS
            return await self.async_step_model()
        return await self.async_step_claude_login()

    async def async_step_claude_login(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Sign in to Claude from here: open the link, paste the code claude.ai shows."""
        url, token = self._data[CONF_BRIDGE_URL], self._data[CONF_BRIDGE_TOKEN]
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                signed_in = await async_login_code(self.hass, url, token, user_input[CONF_LOGIN_CODE])
            except Exception:  # noqa: BLE001
                signed_in = False
            if signed_in:
                self._models = CLAUDE_CODE_MODELS
                return await self.async_step_model()
            errors["base"] = "claude_login_failed"
        try:
            self._login_url = await async_login_start(self.hass, url, token)
        except Exception:  # noqa: BLE001
            return self.async_abort(reason="claude_code_unreachable")
        return self.async_show_form(
            step_id="claude_login",
            data_schema=vol.Schema({vol.Required(CONF_LOGIN_CODE): str}),
            description_placeholders={"login_url": self._login_url},
            errors=errors,
        )

    async def async_step_model(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        provider = self._data[CONF_PROVIDER]
        if user_input is not None:
            return self.async_create_entry(
                title=TITLES.get(provider, "HA Butler"),
                data={**self._data, CONF_MODEL: user_input.get(CONF_MODEL, "")},
            )
        return self.async_show_form(
            step_id="model",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_MODEL, default=_default_model(provider, self._models)): SelectSelector(
                        SelectSelectorConfig(options=self._models, custom_value=True)
                    )
                }
            ),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return ButlerOptionsFlow()


class ButlerOptionsFlow(OptionsFlow):
    """Change model and approval behaviour."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if user_input is not None:
            return self.async_create_entry(data=user_input)
        current = {**self.config_entry.data, **self.config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Optional(CONF_MODEL, default=current.get(CONF_MODEL, "")): str,
                    vol.Required(
                        CONF_CONFIRM_DEVICE_CONTROL,
                        default=current.get(CONF_CONFIRM_DEVICE_CONTROL, False),
                    ): bool,
                }
            ),
        )
