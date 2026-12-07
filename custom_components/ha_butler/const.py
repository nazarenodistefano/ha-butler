"""Constants for HA Butler."""

from __future__ import annotations

DOMAIN = "ha_butler"

CONF_PROVIDER = "provider"
CONF_API_KEY = "api_key"
CONF_MODEL = "model"
CONF_CONFIRM_DEVICE_CONTROL = "confirm_device_control"
CONF_BASE_URL = "base_url"
CONF_CALLBACK_URL = "callback_url"
CONF_BRIDGE_URL = "bridge_url"
CONF_LOGIN_CODE = "code"
CONF_BRIDGE_TOKEN = "bridge_token"
CONF_HOST_ID = "host_id"
CONF_CLIENT_ID = "client_id"
CONF_ACCOUNT = "account"

PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_OPENAI = "openai"
PROVIDER_CHATGPT = "chatgpt"
PROVIDER_LOCAL = "local"
PROVIDER_CLAUDE_CODE = "claude_code"
PROVIDERS = [PROVIDER_CLAUDE_CODE, PROVIDER_CHATGPT, PROVIDER_ANTHROPIC, PROVIDER_OPENAI, PROVIDER_LOCAL]
# Providers that bill the user's subscription instead of an API key.
SUBSCRIPTION_PROVIDERS = (PROVIDER_CLAUDE_CODE, PROVIDER_CHATGPT)

DEFAULT_MODELS = {
    PROVIDER_ANTHROPIC: "claude-opus-5-5",
    PROVIDER_OPENAI: "",
    PROVIDER_CHATGPT: "",
    PROVIDER_LOCAL: "",
    # Empty = the default model of the user's Claude plan in Claude Code.
    PROVIDER_CLAUDE_CODE: "",
}
DEFAULT_LOCAL_URL = "http://homeassistant.local:11434/v1"

# Claude models that accept the server-side refusal fallback ("default" form).
ANTHROPIC_FALLBACK_MODELS = (
    "claude-opus-5-5",
    "claude-opus-5",
    "claude-sonnet-5-5",
    "claude-fable-5",
)
ANTHROPIC_FALLBACK_BETA = "server-side-fallback-2026-07-01"

# ha-mcp registers its toolset as Home Assistant LLM APIs with these ids.
HA_MCP_API_PREFIX = "ha_mcp_tools-"
HA_MCP_TOOLSEARCH_SUFFIX = "-toolsearch"
ASSIST_API_ID = "assist"

PANEL_URL = "ha-butler"
PANEL_COMPONENT = "ha-butler-panel"
STATIC_URL = "/ha_butler_static"
MCP_PATH = "/api/ha_butler/mcp"

MAX_TOOL_ROUNDS = 25
APPROVAL_TIMEOUT_SECONDS = 600
VERSION = "0.3.0"

REPOSITORY_URL = "https://github.com/nazarenodistefano/ha-butler"
# Opens the add-on page in the user's own Home Assistant, adding the repository first
# if needed. The slug prefix is the Supervisor's sha1(repository URL)[:8].
ADDON_SLUG = "a2c95475_ha_butler_claude_code"
ADDON_REPOSITORY_LINK = (
    "https://my.home-assistant.io/redirect/supervisor_addon/"
    f"?addon={ADDON_SLUG}&repository_url=https%3A%2F%2Fgithub.com%2Fnazarenodistefano%2Fha-butler"
)
