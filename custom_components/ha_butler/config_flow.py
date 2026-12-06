"""Config flow: choose Claude or OpenAI, paste the API key, pick a model."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import callback
from homeassistant.helpers.selector import (
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .const import (
    CONF_API_KEY,
    CONF_CONFIRM_DEVICE_CONTROL,
    CONF_MODEL,
    CONF_PROVIDER,
    DEFAULT_MODELS,
    DOMAIN,
    PROVIDER_ANTHROPIC,
    PROVIDERS,
)
from .providers import async_create_client, async_list_models

TITLES = {PROVIDER_ANTHROPIC: "HA Butler (Claude)", "openai": "HA Butler (OpenAI)"}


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

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        errors: dict[str, str] = {}
        if user_input is not None:
            try:
                client = await async_create_client(self.hass, user_input[CONF_PROVIDER], user_input[CONF_API_KEY])
                self._models = await async_list_models(client, user_input[CONF_PROVIDER])
            except Exception:  # noqa: BLE001 - any failure means the key does not work
                errors["base"] = "invalid_auth"
            else:
                self._data = user_input
                return await self.async_step_model()

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_PROVIDER, default=PROVIDER_ANTHROPIC): SelectSelector(
                        SelectSelectorConfig(
                            options=PROVIDERS,
                            translation_key="provider",
                            mode=SelectSelectorMode.LIST,
                        )
                    ),
                    vol.Required(CONF_API_KEY): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
                }
            ),
            errors=errors,
        )

    async def async_step_model(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        provider = self._data[CONF_PROVIDER]
        if user_input is not None:
            return self.async_create_entry(
                title=TITLES.get(provider, "HA Butler"),
                data={**self._data, CONF_MODEL: user_input[CONF_MODEL]},
            )
        return self.async_show_form(
            step_id="model",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_MODEL, default=_default_model(provider, self._models)): SelectSelector(
                        SelectSelectorConfig(options=self._models, custom_value=True, sort=True)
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
                    vol.Required(CONF_MODEL, default=current.get(CONF_MODEL, "")): str,
                    vol.Required(
                        CONF_CONFIRM_DEVICE_CONTROL,
                        default=current.get(CONF_CONFIRM_DEVICE_CONTROL, False),
                    ): bool,
                }
            ),
        )
