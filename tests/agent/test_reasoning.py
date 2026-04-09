"""Tests for the deep_think reasoning tool (tools/reasoning.py).

Tests cover pure functions (sanitisation, prompt building, truncation,
pre-flight checks) and the async background task lifecycle. The Claude CLI
subprocess is always mocked — no real CLI calls.
"""

import asyncio
import json
import subprocess

from unittest.mock import AsyncMock, MagicMock, patch

import pytest

from livekit.agents import ToolError

# Import with Gmail auth mocked out (agent.py runs it at import time)
with patch("core.gmail.client.get_gmail_service", return_value=MagicMock()):
    from agent.tools.reasoning import (
        _MAX_TASK_LENGTH,
        _USERDATA_TASK_KEY,
        _build_subagent_prompt,
        _check_cli_auth,
        _check_cli_available,
        _run_claude,
        _run_deep_think_background,
        _sanitise_task,
        _truncate_to_word_boundary,
        cancel_deep_think,
    )


# --------------- _sanitise_task ---------------


class TestSanitiseTask:
    def test_passthrough_normal_text(self):
        assert _sanitise_task("Analyze this article") == "Analyze this article"

    def test_preserves_newlines_and_tabs(self):
        assert _sanitise_task("line1\nline2\ttab") == "line1\nline2\ttab"

    def test_strips_control_characters(self):
        assert _sanitise_task("hello\x00\x01\x7fworld") == "helloworld"

    def test_truncates_long_input(self):
        long_task = "a" * (_MAX_TASK_LENGTH + 500)
        result = _sanitise_task(long_task)
        assert len(result) == _MAX_TASK_LENGTH

    def test_short_input_not_truncated(self):
        task = "short task"
        assert _sanitise_task(task) == task


# --------------- _build_subagent_prompt ---------------


class TestBuildPrompt:
    def test_contains_task(self):
        prompt = _build_subagent_prompt("Compare RAG approaches")
        assert "Compare RAG approaches" in prompt

    def test_contains_project_context(self):
        prompt = _build_subagent_prompt("anything")
        assert "newsletter-assistant" in prompt
        assert "services/agent/src/agent/" in prompt

    def test_requests_spoken_style(self):
        prompt = _build_subagent_prompt("anything")
        assert "spoken-friendly" in prompt
        assert "400 words" in prompt


# --------------- _truncate_to_word_boundary ---------------


class TestTruncateToWordBoundary:
    def test_short_text_unchanged(self):
        assert _truncate_to_word_boundary("Hello world.", 100) == "Hello world."

    def test_cuts_at_sentence_boundary(self):
        text = "First sentence. Second sentence. Third sentence."
        result = _truncate_to_word_boundary(text, 35)
        assert result == "First sentence. Second sentence."

    def test_cuts_at_exclamation(self):
        text = "Amazing! Wonderful! Great stuff here."
        result = _truncate_to_word_boundary(text, 20)
        assert result == "Amazing! Wonderful!"

    def test_cuts_at_question_mark(self):
        text = "Is this working? Yes it is. More text follows."
        result = _truncate_to_word_boundary(text, 20)
        assert result == "Is this working?"

    def test_falls_back_to_word_boundary(self):
        text = "word1 word2 word3 word4 word5 word6 word7 word8"
        result = _truncate_to_word_boundary(text, 25)
        assert result.endswith("That's the key points so far.")
        assert "word1" in result

    def test_exact_length_unchanged(self):
        text = "Exact."
        assert _truncate_to_word_boundary(text, 6) == "Exact."

    def test_does_not_cut_in_first_half(self):
        # Sentence boundary in first half should be ignored (too aggressive)
        text = "Hi. " + "x" * 200
        result = _truncate_to_word_boundary(text, 100)
        # Should not cut at "Hi." since idx=2 < 50 (max_chars // 2)
        assert len(result) > 10


# --------------- _check_cli_available ---------------


class TestCheckCliAvailable:
    def test_raises_when_not_found(self):
        with patch("agent.tools.reasoning.shutil.which", return_value=None):
            with pytest.raises(ToolError, match="not installed"):
                _check_cli_available()

    def test_passes_when_found(self):
        with patch(
            "agent.tools.reasoning.shutil.which", return_value="/usr/bin/claude"
        ):
            _check_cli_available()  # Should not raise


# --------------- _check_cli_auth ---------------


class TestCheckCliAuth:
    def _mock_auth_result(self, stdout: str, returncode: int = 0):
        return subprocess.CompletedProcess(
            args=[], returncode=returncode, stdout=stdout, stderr=""
        )

    def test_passes_when_logged_in(self):
        result = self._mock_auth_result(json.dumps({"loggedIn": True, "email": "a@b"}))
        with patch("agent.tools.reasoning.subprocess.run", return_value=result):
            _check_cli_auth()  # Should not raise

    def test_raises_when_not_logged_in(self):
        result = self._mock_auth_result(json.dumps({"loggedIn": False}))
        with patch("agent.tools.reasoning.subprocess.run", return_value=result):
            with pytest.raises(ToolError, match="authentication has expired"):
                _check_cli_auth()

    def test_swallows_timeout(self):
        with patch(
            "agent.tools.reasoning.subprocess.run",
            side_effect=subprocess.TimeoutExpired(cmd="claude", timeout=10),
        ):
            _check_cli_auth()  # Should not raise

    def test_swallows_json_error(self):
        result = self._mock_auth_result("not json")
        with patch("agent.tools.reasoning.subprocess.run", return_value=result):
            _check_cli_auth()  # Should not raise

    def test_swallows_os_error(self):
        with patch(
            "agent.tools.reasoning.subprocess.run",
            side_effect=OSError("no such file"),
        ):
            _check_cli_auth()  # Should not raise


# --------------- _run_claude ---------------


class TestRunClaude:
    @pytest.fixture
    def success_response(self):
        return json.dumps(
            {
                "result": "Analysis complete.",
                "session_id": "abc",
                "duration_ms": 5000,
                "total_cost_usd": 0.05,
                "usage": {"input_tokens": 100, "output_tokens": 50},
            }
        )

    @pytest.mark.asyncio
    async def test_returns_parsed_response(self, success_response):
        mock_proc = AsyncMock()
        mock_proc.pid = 12345
        mock_proc.communicate.return_value = (
            success_response.encode(),
            b"",
        )
        mock_proc.returncode = 0

        with patch(
            "agent.tools.reasoning.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ):
            response = await _run_claude("test prompt", ["Read"])

        assert response["result"] == "Analysis complete."
        assert response["duration_ms"] == 5000

    @pytest.mark.asyncio
    async def test_raises_on_non_zero_exit(self):
        mock_proc = AsyncMock()
        mock_proc.pid = 12345
        mock_proc.communicate.return_value = (b"", b"auth error")
        mock_proc.returncode = 1

        with patch(
            "agent.tools.reasoning.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ):
            with pytest.raises(ToolError, match="Deep analysis failed"):
                await _run_claude("test prompt", ["Read"])

    @pytest.mark.asyncio
    async def test_raises_on_timeout(self):
        mock_proc = AsyncMock()
        mock_proc.pid = 12345
        mock_proc.communicate.side_effect = asyncio.TimeoutError()
        mock_proc.kill = MagicMock()
        mock_proc.wait = AsyncMock()

        with patch(
            "agent.tools.reasoning.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ):
            with pytest.raises(asyncio.TimeoutError):
                await _run_claude("test prompt", ["Read"])
            mock_proc.kill.assert_called_once()

    @pytest.mark.asyncio
    async def test_handles_non_json_stdout(self):
        mock_proc = AsyncMock()
        mock_proc.pid = 12345
        mock_proc.communicate.return_value = (b"plain text result", b"")
        mock_proc.returncode = 0

        with patch(
            "agent.tools.reasoning.asyncio.create_subprocess_exec",
            return_value=mock_proc,
        ):
            response = await _run_claude("test prompt", ["Read"])

        assert response["result"] == "plain text result"


# --------------- _run_deep_think_background ---------------


class TestRunDeepThinkBackground:
    @pytest.fixture
    def mock_session(self):
        session = MagicMock()
        session.userdata = {}
        session.say = MagicMock()
        return session

    @pytest.fixture
    def success_response(self):
        return {
            "result": "The analysis shows interesting patterns.",
            "duration_ms": 10000,
            "total_cost_usd": 0.10,
            "usage": {"input_tokens": 500, "output_tokens": 200},
        }

    @pytest.mark.asyncio
    async def test_success_speaks_result(self, mock_session, success_response):
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                return_value=success_response,
            ),
            patch("agent.tools.reasoning.append_tool_call") as mock_append,
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        mock_session.say.assert_called_once()
        spoken = mock_session.say.call_args[0][0]
        assert "interesting patterns" in spoken

        # Should have recorded running + done
        assert mock_append.call_count == 2
        first_call = mock_append.call_args_list[0]
        assert "status:running" in first_call.kwargs.get(
            "result", first_call[1].get("result", "")
        )

    @pytest.mark.asyncio
    async def test_timeout_speaks_error(self, mock_session):
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                side_effect=asyncio.TimeoutError(),
            ),
            patch("agent.tools.reasoning.append_tool_call") as mock_append,
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        mock_session.say.assert_called_once()
        assert "could not be completed" in mock_session.say.call_args[0][0]

        # Should have recorded running + failed
        assert mock_append.call_count == 2

    @pytest.mark.asyncio
    async def test_empty_result_speaks_message(self, mock_session):
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                return_value={"result": ""},
            ),
            patch("agent.tools.reasoning.append_tool_call") as mock_append,
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        mock_session.say.assert_called_once()
        assert "didn't produce a result" in mock_session.say.call_args[0][0]

        # Should have recorded running + empty
        assert mock_append.call_count == 2

    @pytest.mark.asyncio
    async def test_cancellation_records_status(self, mock_session):
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                side_effect=asyncio.CancelledError(),
            ),
            patch("agent.tools.reasoning.append_tool_call") as mock_append,
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        # Should not speak on cancellation
        mock_session.say.assert_not_called()

        # Should have recorded running + cancelled
        assert mock_append.call_count == 2
        last_call_result = mock_append.call_args_list[1][1].get(
            "result", mock_append.call_args_list[1].kwargs.get("result", "")
        )
        assert "cancelled" in last_call_result

    @pytest.mark.asyncio
    async def test_clears_task_handle_on_success(self, mock_session, success_response):
        mock_session.userdata[_USERDATA_TASK_KEY] = "placeholder"

        with (
            patch(
                "agent.tools.reasoning._run_claude",
                return_value=success_response,
            ),
            patch("agent.tools.reasoning.append_tool_call"),
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        assert _USERDATA_TASK_KEY not in mock_session.userdata

    @pytest.mark.asyncio
    async def test_clears_task_handle_on_error(self, mock_session):
        mock_session.userdata[_USERDATA_TASK_KEY] = "placeholder"

        with (
            patch(
                "agent.tools.reasoning._run_claude",
                side_effect=RuntimeError("boom"),
            ),
            patch("agent.tools.reasoning.append_tool_call"),
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        assert _USERDATA_TASK_KEY not in mock_session.userdata

    @pytest.mark.asyncio
    async def test_truncates_long_result(self, mock_session):
        long_result = "word " * 2000  # ~10000 chars
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                return_value={
                    "result": long_result,
                    "duration_ms": 0,
                    "total_cost_usd": 0,
                },
            ),
            patch("agent.tools.reasoning.append_tool_call"),
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "inv123"
            )

        spoken = mock_session.say.call_args[0][0]
        assert len(spoken) < len(long_result)

    @pytest.mark.asyncio
    async def test_invocation_id_in_session_store(self, mock_session, success_response):
        with (
            patch(
                "agent.tools.reasoning._run_claude",
                return_value=success_response,
            ),
            patch("agent.tools.reasoning.append_tool_call") as mock_append,
        ):
            await _run_deep_think_background(
                mock_session, "sess-1", "analyze this", ["Read"], "abc123"
            )

        for call in mock_append.call_args_list:
            args_value = call[1].get("arguments", call.kwargs.get("arguments", ""))
            assert "[abc123]" in args_value


# --------------- cancel_deep_think ---------------


class TestCancelDeepThink:
    def test_cancels_running_task(self):
        mock_task = MagicMock()
        mock_task.done.return_value = False

        session = MagicMock()
        session.userdata = {_USERDATA_TASK_KEY: mock_task}

        cancel_deep_think(session)
        mock_task.cancel.assert_called_once()

    def test_skips_completed_task(self):
        mock_task = MagicMock()
        mock_task.done.return_value = True

        session = MagicMock()
        session.userdata = {_USERDATA_TASK_KEY: mock_task}

        cancel_deep_think(session)
        mock_task.cancel.assert_not_called()

    def test_no_task_is_noop(self):
        session = MagicMock()
        session.userdata = {}

        cancel_deep_think(session)  # Should not raise
