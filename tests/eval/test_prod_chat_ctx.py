# tests/eval/test_prod_chat_ctx.py
# Fixture turns -> LiveKit ChatContext, so the eval harness hands the model the
# same object production hands it.
#
# The previous approach hand-rolled a Chat-Completions-to-Responses converter
# inside the eval package. It diverged from production in two ways that a
# reading of the code would not surface: it dropped the system message (passing
# the prompt as the top-level `instructions` parameter) where production keeps
# it as a `system` ITEM in `input`, and it emitted `function_call` items before
# the assistant's content where production emits the message first. Role
# authority is load-bearing in this project — a card-ablation eval found a
# system-role block structurally out-ranks a tool-role source — so moving the
# prompt between `instructions` and a system item is not a cosmetic difference.
#
# These tests assert against `to_provider_format`, production's own converter,
# so the two cannot drift by construction.

from eval._shared.prod_chat_ctx import build_chat_ctx


def _responses_items(messages):
    ctx = build_chat_ctx(messages)
    items, _ = ctx.to_provider_format(format="openai.responses")
    return items


class TestSystemPromptPlacement:
    def test_system_prompt_stays_an_input_item(self):
        """Production sends the prompt as a system-role item, not as the
        top-level `instructions` parameter."""
        items = _responses_items(
            [
                {"role": "system", "content": "SYSTEM PROMPT"},
                {"role": "user", "content": "read medium"},
            ]
        )
        assert items[0] == {"role": "system", "content": "SYSTEM PROMPT"}
        assert items[1]["role"] == "user"


class TestToolCallShape:
    _TURNS = [
        {"role": "system", "content": "S"},
        {"role": "user", "content": "read medium"},
        {
            "role": "assistant",
            "content": "Let me look.",
            "tool_calls": [
                {
                    "id": "c0",
                    "type": "function",
                    "function": {
                        "name": "fetch_subscription",
                        "arguments": '{"source": "medium"}',
                    },
                }
            ],
        },
        {"role": "tool", "tool_call_id": "c0", "content": "Found 1 email"},
        {"role": "user", "content": "the first one"},
    ]

    def test_assistant_message_precedes_its_tool_call(self):
        """Production emits the message first, then the function_call items."""
        items = _responses_items(self._TURNS)
        kinds = [i.get("type") or i.get("role") for i in items]
        assert kinds.index("assistant") < kinds.index("function_call")

    def test_function_call_carries_name_and_arguments(self):
        call = next(
            i for i in _responses_items(self._TURNS) if i.get("type") == "function_call"
        )
        assert call["name"] == "fetch_subscription"
        assert call["arguments"] == '{"source": "medium"}'

    def test_tool_result_becomes_function_call_output_with_matching_call_id(self):
        items = _responses_items(self._TURNS)
        call = next(i for i in items if i.get("type") == "function_call")
        out = next(i for i in items if i.get("type") == "function_call_output")
        assert out["call_id"] == call["call_id"]
        assert out["output"] == "Found 1 email"

    def test_final_user_turn_is_last(self):
        items = _responses_items(self._TURNS)
        assert items[-1] == {"role": "user", "content": "the first one"}


class TestChatCompletionsShapeToo:
    """The same context must also render for a Chat Completions backend — the
    Ollama fallback stays on that surface, so one context serves both."""

    def test_renders_for_chat_completions(self):
        ctx = build_chat_ctx(
            [
                {"role": "system", "content": "S"},
                {"role": "user", "content": "hi"},
            ]
        )
        items, _ = ctx.to_provider_format(format="openai")
        assert items[0]["role"] == "system"
        assert items[-1]["role"] == "user"


class TestParallelToolCalls:
    """A turn with two tool calls must serialise as one group — LiveKit groups
    an assistant message with its calls by the message's item id (or the
    calls' shared `group_id`), then emits message, calls, outputs in order.
    Ungrouped calls serialise differently from a real production turn."""

    _TURNS = [
        {"role": "user", "content": "check both"},
        {
            "role": "assistant",
            "content": "Checking both.",
            "tool_calls": [
                {
                    "id": "c1",
                    "type": "function",
                    "function": {
                        "name": "fetch_subscription",
                        "arguments": '{"source": "medium"}',
                    },
                },
                {
                    "id": "c2",
                    "type": "function",
                    "function": {"name": "recall", "arguments": '{"query": "rag"}'},
                },
            ],
        },
        {"role": "tool", "tool_call_id": "c1", "content": "one"},
        {"role": "tool", "tool_call_id": "c2", "content": "two"},
    ]

    def test_both_calls_share_the_assistant_turns_group(self):
        from eval._shared.prod_chat_ctx import build_chat_ctx

        ctx = build_chat_ctx(self._TURNS)
        calls = [i for i in ctx.items if getattr(i, "type", "") == "function_call"]
        assert len(calls) == 2
        groups = {c.group_id for c in calls}
        assert (
            len(groups) == 1 and None not in groups
        ), f"parallel calls are not grouped: {groups}"

    def test_emitted_order_is_message_then_both_calls_then_both_outputs(self):
        from eval._shared.prod_chat_ctx import build_chat_ctx

        items, _ = build_chat_ctx(self._TURNS).to_provider_format(
            format="openai.responses"
        )
        kinds = [i.get("type") or i.get("role") for i in items]
        assert kinds == [
            "user",
            "assistant",
            "function_call",
            "function_call",
            "function_call_output",
            "function_call_output",
        ]
