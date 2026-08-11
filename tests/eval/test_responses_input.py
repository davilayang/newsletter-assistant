# tests/eval/test_responses_input.py
# Chat-Completions-shaped fixture turns -> Responses API `input` list.
# Eval fixtures are authored in the Chat Completions message shape; once
# production runs on the Responses API the runners have to send the same
# conversation through the other surface, or they measure a code path
# production no longer takes.

from eval._shared.common import to_responses_input


class TestPlainMessages:
    def test_system_message_is_dropped(self):
        """The system prompt travels as the top-level `instructions`
        parameter, not as an input item."""
        out = to_responses_input(
            [
                {"role": "system", "content": "be brief"},
                {"role": "user", "content": "hi"},
            ]
        )
        assert out == [{"role": "user", "content": "hi"}]

    def test_user_and_assistant_text_survive(self):
        out = to_responses_input(
            [
                {"role": "system", "content": "s"},
                {"role": "user", "content": "what's new?"},
                {"role": "assistant", "content": "the RAG piece"},
            ]
        )
        assert out == [
            {"role": "user", "content": "what's new?"},
            {"role": "assistant", "content": "the RAG piece"},
        ]


class TestToolCalls:
    _TURNS = [
        {"role": "system", "content": "s"},
        {"role": "user", "content": "read medium"},
        {
            "role": "assistant",
            "content": None,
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
    ]

    def test_assistant_tool_call_becomes_function_call_item(self):
        out = to_responses_input(self._TURNS)
        assert out[1] == {
            "type": "function_call",
            "call_id": "c0",
            "name": "fetch_subscription",
            "arguments": '{"source": "medium"}',
        }

    def test_tool_result_becomes_function_call_output_item(self):
        out = to_responses_input(self._TURNS)
        assert out[2] == {
            "type": "function_call_output",
            "call_id": "c0",
            "output": "Found 1 email",
        }

    def test_content_free_assistant_turn_emits_no_message_item(self):
        """An assistant turn that only carries tool calls must not also emit an
        empty message item — the API rejects empty content."""
        out = to_responses_input(self._TURNS)
        assert not any(item.get("role") == "assistant" for item in out)

    def test_call_ids_are_preserved_across_the_pair(self):
        out = to_responses_input(self._TURNS)
        assert out[1]["call_id"] == out[2]["call_id"]
