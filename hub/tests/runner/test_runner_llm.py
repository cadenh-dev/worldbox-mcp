"""Check provider request and response translation with in-process SDK stubs."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest

from aigod.runner.llm import AnthropicClient, LlmRequestError, OpenAICompatClient

TOOLS = [
    {
        "type": "function",
        "function": {
            "name": "whoami",
            "description": "Show the current identity.",
            "parameters": {"type": "object", "properties": {}},
        },
    }
]
CONTEXT = [{"role": "system", "content": "Play WorldBox."}, {"role": "user", "content": "Act."}]
ASSISTANT = {
    "role": "assistant",
    "content": None,
    "tool_calls": [
        {"id": "one", "type": "function", "function": {"name": "whoami", "arguments": "{}"}},
        {"id": "two", "type": "function", "function": {"name": "whoami", "arguments": "{}"}},
    ],
}
RESULTS = [{"role": "tool", "tool_call_id": call_id, "content": "{}"} for call_id in ["one", "two"]]


async def test_openai_compatible_preserves_continuation_fields():
    extra = {"google": {"thought_signature": "stub"}}
    create = AsyncMock(
        return_value=SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(
                        content=None,
                        tool_calls=[
                            SimpleNamespace(
                                id="one",
                                function=SimpleNamespace(name="whoami", arguments="{}"),
                                extra_content=extra,
                            )
                        ],
                    )
                )
            ],
            usage=SimpleNamespace(prompt_tokens=80, completion_tokens=4),
        )
    )
    client = OpenAICompatClient(
        "https://example.invalid", "GEMINI_API_KEY", "test", output_token_parameter="max_tokens"
    )
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )

    response = await client.chat(CONTEXT, TOOLS, "gemini:test", 100)
    assert (response.model, response.tokens_in, response.tokens_out, response.usd) == (
        "gemini:test",
        80,
        4,
        None,
    )
    [call] = response.tool_calls
    assert (call.id, call.args) == ("one", {})
    assistant = {
        **ASSISTANT,
        "tool_calls": [dict(ASSISTANT["tool_calls"][0])],
    }
    response.add_continuation_data(assistant)
    await client.chat([*CONTEXT, assistant, RESULTS[0]], TOOLS, "gemini:test", 100)
    sent = create.call_args.kwargs
    assert sent["messages"][2]["tool_calls"][0]["extra_content"] == extra
    assert sent["tools"] == TOOLS and sent["model"] == "test" and sent["max_tokens"] == 100


async def test_anthropic_groups_tool_results_and_counts_tokens():
    create = AsyncMock(
        return_value=SimpleNamespace(
            usage=SimpleNamespace(
                input_tokens=80,
                cache_creation_input_tokens=10,
                cache_read_input_tokens=5,
                output_tokens=4,
            ),
            content=[
                SimpleNamespace(type="text", text="I am ready."),
                SimpleNamespace(type="tool_use", name="whoami", id="three", input={}),
            ],
        )
    )
    client = AnthropicClient("ANTHROPIC_API_KEY", "test")
    client._client = SimpleNamespace(messages=SimpleNamespace(create=create))

    response = await client.chat([*CONTEXT, ASSISTANT, *RESULTS], TOOLS, "anthropic:test", 100)
    assert response.content == "I am ready."
    assert (response.tokens_in, response.tokens_out) == (95, 4)
    assert response.tool_calls[0].id == "three"
    sent = create.call_args.kwargs
    assert sent["system"] == "Play WorldBox."
    assert sent["messages"][-1] == {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": "one", "content": "{}"},
            {"type": "tool_result", "tool_use_id": "two", "content": "{}"},
        ],
    }
    assert sent["tools"][0]["input_schema"] == TOOLS[0]["function"]["parameters"]


async def test_provider_exception_reports_status_without_response_body():
    class Rejected(Exception):
        status_code = 503

    create = AsyncMock(side_effect=Rejected("provider response body"))
    client = OpenAICompatClient(None, "OPENAI_API_KEY", "test")
    client._client = SimpleNamespace(
        chat=SimpleNamespace(completions=SimpleNamespace(create=create))
    )
    with pytest.raises(LlmRequestError) as caught:
        await client.chat(CONTEXT, TOOLS, "openai:test", 100)
    assert str(caught.value) == "LLM provider returned HTTP 503"
    assert caught.value.retryable and caught.value.uncertain_charge
