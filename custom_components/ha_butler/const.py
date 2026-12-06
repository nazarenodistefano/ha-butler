"""Constants for HA Butler."""

from __future__ import annotations

DOMAIN = "ha_butler"

CONF_PROVIDER = "provider"
CONF_API_KEY = "api_key"
CONF_MODEL = "model"
CONF_CONFIRM_DEVICE_CONTROL = "confirm_device_control"

PROVIDER_ANTHROPIC = "anthropic"
PROVIDER_OPENAI = "openai"
PROVIDERS = [PROVIDER_ANTHROPIC, PROVIDER_OPENAI]

DEFAULT_MODELS = {
    PROVIDER_ANTHROPIC: "claude-opus-5-5",
    PROVIDER_OPENAI: "",
}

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

MAX_TOOL_ROUNDS = 25
APPROVAL_TIMEOUT_SECONDS = 600
VERSION = "0.1.0"
