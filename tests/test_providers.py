"""Provider adapters, with real SDK response types and a fake client."""

from types import SimpleNamespace

from anthropic.types import Message
from openai.types.chat import ChatCompletion

from custom_components.ha_butler.providers import AnthropicProvider, OpenAIProvider, ToolSpec

TOOLS = [ToolSpec("ha_get_state", "Read a state", {"type": "object", "properties": {}})]


class FakeCreate:
    def __init__(self, response):
        self.response = response
        self.kwargs = None

    async def create(self, **kwargs):
        self.kwargs = kwargs
        return self.response


async def test_anthropic_tool_call_and_history() -> None:
    message = Message.model_validate(
        {
            "id": "msg_1",
            "type": "message",
            "role": "assistant",
            "model": "claude-opus-5-5",
            "stop_reason": "tool_use",
            "stop_sequence": None,
            "usage": {"input_tokens": 1, "output_tokens": 1},
            "content": [
                {"type": "text", "text": "Leggo il sensore."},
                {"type": "tool_use", "id": "tu_1", "name": "ha_get_state", "input": {"entity_id": "sensor.t"}},
            ],
        }
    )
    messages = FakeCreate(message)
    provider = AnthropicProvider(SimpleNamespace(messages=messages), "claude-opus-5-5")
    provider.add_user("che temperatura c'è?")
    result = await provider.step("system", TOOLS)

    assert result.text == "Leggo il sensore."
    assert [(c.id, c.name, c.args) for c in result.tool_calls] == [("tu_1", "ha_get_state", {"entity_id": "sensor.t"})]
    assert messages.kwargs["tools"][0]["input_schema"] == TOOLS[0].schema
    assert messages.kwargs["extra_body"] == {"fallbacks": "default"}
    assert provider.history[-1]["role"] == "assistant"
    assert provider.history[-1]["content"][1]["type"] == "tool_use"

    provider.add_tool_results([("tu_1", '{"state": "21"}', False)])
    assert provider.history[-1]["content"][0] == {
        "type": "tool_result",
        "tool_use_id": "tu_1",
        "content": '{"state": "21"}',
        "is_error": False,
    }


async def test_openai_tool_call_and_history() -> None:
    completion = ChatCompletion.model_validate(
        {
            "id": "c1",
            "object": "chat.completion",
            "created": 0,
            "model": "gpt-test",
            "choices": [
                {
                    "index": 0,
                    "finish_reason": "tool_calls",
                    "message": {
                        "role": "assistant",
                        "content": None,
                        "tool_calls": [
                            {
                                "id": "call_1",
                                "type": "function",
                                "function": {"name": "ha_get_state", "arguments": '{"entity_id": "sensor.t"}'},
                            }
                        ],
                    },
                }
            ],
        }
    )
    completions = FakeCreate(completion)
    provider = OpenAIProvider(SimpleNamespace(chat=SimpleNamespace(completions=completions)), "gpt-test")
    provider.add_user("ciao")
    result = await provider.step("system", TOOLS)

    assert [(c.id, c.args) for c in result.tool_calls] == [("call_1", {"entity_id": "sensor.t"})]
    assert completions.kwargs["messages"][0] == {"role": "system", "content": "system"}
    assert completions.kwargs["tools"][0]["function"]["name"] == "ha_get_state"
    provider.add_tool_results([("call_1", "{}", False)])
    assert provider.history[-1] == {"role": "tool", "tool_call_id": "call_1", "content": "{}"}
