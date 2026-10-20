"""Run identity + per-probe tracing for merge-gate runs.

`run_id` is the one string that joins the three stores a gate run writes to:
the Langfuse session, `results/<run_id>.json`, and the Notion "Eval Runs" row.
Without it, a Langfuse session three weeks later cannot be traced back to the
JSON report that says what actually failed.
"""

import subprocess

import pytest

from eval._shared import run_context


def _git(repo, *args: str) -> None:
    subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)


@pytest.fixture
def clean_repo(tmp_path):
    """A real git repo with one commit and nothing outstanding."""
    _git(tmp_path, "init", "-q")
    _git(tmp_path, "config", "user.email", "t@example.com")
    _git(tmp_path, "config", "user.name", "t")
    (tmp_path / "a.txt").write_text("one\n")
    _git(tmp_path, "add", "a.txt")
    _git(tmp_path, "commit", "-qm", "first")
    return tmp_path


class TestDirtyDetection:
    def test_clean_tree_is_not_dirty(self, clean_repo):
        assert run_context._is_dirty(cwd=clean_repo) is False

    def test_unstaged_edit_is_dirty(self, clean_repo):
        (clean_repo / "a.txt").write_text("two\n")
        assert run_context._is_dirty(cwd=clean_repo) is True

    def test_staged_only_edit_is_dirty(self, clean_repo):
        """`git diff --quiet` exits 0 here and would report the run clean."""
        (clean_repo / "a.txt").write_text("two\n")
        _git(clean_repo, "add", "a.txt")
        assert run_context._is_dirty(cwd=clean_repo) is True

    def test_untracked_file_is_dirty(self, clean_repo):
        """The 2026-09-12 gate run was dirty in exactly this way — three
        uncommitted docs — and a bare sha would have claimed it reflected a
        commit it did not."""
        (clean_repo / "notes.md").write_text("scratch\n")
        assert run_context._is_dirty(cwd=clean_repo) is True


class TestRunId:
    def test_dirty_tree_marks_the_run_id(self, monkeypatch):
        monkeypatch.delenv("EVAL_RUN_ID", raising=False)
        monkeypatch.setattr(run_context, "_short_sha", lambda: "571cc62a")
        monkeypatch.setattr(run_context, "_is_dirty", lambda: True)

        run_id = run_context.make_run_id("turn_decisions")

        assert run_id.startswith("turn_decisions_571cc62a-dirty_")

    def test_clean_tree_carries_the_bare_sha(self, monkeypatch):
        monkeypatch.delenv("EVAL_RUN_ID", raising=False)
        monkeypatch.setattr(run_context, "_short_sha", lambda: "571cc62a")
        monkeypatch.setattr(run_context, "_is_dirty", lambda: False)

        assert run_context.make_run_id("turn_decisions").startswith(
            "turn_decisions_571cc62a_"
        )

    def test_an_inherited_run_id_wins(self, monkeypatch):
        """A wrapper running both halves of the gate exports EVAL_RUN_ID so the
        two surfaces land in one Langfuse session."""
        monkeypatch.setenv("EVAL_RUN_ID", "gate_deadbeef_20260914T1000Z")

        assert (
            run_context.make_run_id("turn_decisions") == "gate_deadbeef_20260914T1000Z"
        )


# ---------------------------------------------------------------------------
# Per-probe tracing. Each probe gets its own root span; its `gate_pass` score
# must attach to THAT span's trace.
# ---------------------------------------------------------------------------


@pytest.fixture
def real_tracer(monkeypatch):
    """A real OTel TracerProvider, so spans carry genuine distinct trace ids.

    Installed locally rather than globally — `set_tracer_provider` is
    process-wide and effectively one-shot, so a test must not claim it.
    """
    from opentelemetry import trace as otel_trace
    from opentelemetry.sdk.trace import TracerProvider

    provider = TracerProvider()
    monkeypatch.setattr(
        otel_trace, "get_tracer", lambda *a, **k: provider.get_tracer(*a)
    )
    return provider


@pytest.fixture
def posted(monkeypatch):
    calls: list[dict] = []
    monkeypatch.setattr(run_context, "_score_sink", lambda **kw: calls.append(kw))
    return calls


class TestGatePassScore:
    def test_score_lands_on_the_probe_own_trace(self, real_tracer, posted):
        with run_context.probe_trace("turn_decisions__a") as probe:
            own_trace_id = probe.trace_id

        assert posted == [{"trace_id": own_trace_id, "name": "gate_pass", "value": 1.0}]

    def test_two_probes_get_two_trace_ids(self, real_tracer, posted):
        """The guard against reading `agent.tracing.get_trace_id()`, which is
        process-global and first-wins — every probe's score would attach to the
        FIRST probe's trace, which looks entirely plausible in Langfuse."""
        with run_context.probe_trace("turn_decisions__a"):
            pass
        with run_context.probe_trace("turn_decisions__b") as probe_b:
            probe_b.record((AssertionError, AssertionError("red"), None))

        assert [p["value"] for p in posted] == [1.0, 0.0]
        assert posted[0]["trace_id"] != posted[1]["trace_id"]

    def test_a_skip_is_not_scored(self, real_tracer, posted):
        """A rate-limited or quarantined probe measured nothing. Scoring it 0
        would read as a regression; scoring it 1 would hide one."""
        from _pytest.outcomes import Skipped

        with run_context.probe_trace("turn_decisions__quarantined") as probe:
            probe.record((Skipped, Skipped("quarantined"), None))

        assert posted == []

    def test_probe_name_is_exposed_while_the_span_is_open(self, real_tracer, posted):
        """`current_trace_name` is what stops every eval trace being labelled
        "voice_session" — the span processor stamps it on every span."""
        assert run_context.current_trace_name() is None
        with run_context.probe_trace("turn_decisions__a"):
            assert run_context.current_trace_name() == "turn_decisions__a"
        assert run_context.current_trace_name() is None


class TestSpanNesting:
    @pytest.mark.asyncio
    async def test_a_span_opened_inside_an_awaited_body_nests_under_the_probe(
        self, real_tracer, posted
    ):
        """What makes the probe's trace show the LLM call at all.

        LiveKit opens its `llm_request` span deep inside the awaited turn, and
        contextvars carry the probe's span across the awaits — but only while
        the probe span is still open. A root span exited before the response
        stream is consumed would leave the LLM span parentless.
        """
        import asyncio

        from opentelemetry import trace as otel_trace

        async def inner_llm_call():
            await asyncio.sleep(0)
            with otel_trace.get_tracer("livekit").start_as_current_span(
                "llm_request"
            ) as child:
                return format(child.get_span_context().trace_id, "032x")

        with run_context.probe_trace("turn_decisions__a") as probe:
            child_trace_id = await inner_llm_call()

        assert child_trace_id == probe.trace_id


class TestTracingNeverFailsAGate:
    def test_a_broken_exporter_leaves_a_passing_probe_passing(
        self, real_tracer, monkeypatch
    ):
        """Verify non-vacuously: a wrong key, a dead network, a broken sink —
        none of them may turn a green probe red."""

        def _explode(**kwargs):
            raise RuntimeError("401 Unauthorized from Langfuse")

        monkeypatch.setattr(run_context, "_score_sink", _explode)

        with run_context.probe_trace("turn_decisions__a") as probe:
            pass

        assert probe.score == 1.0

    def test_no_provider_installed_means_no_score_and_no_error(self, posted):
        """The default OTel provider is a no-op; its span context carries trace
        id 0, so there is nothing to attach a score to."""
        with run_context.probe_trace("turn_decisions__a") as probe:
            pass

        assert probe.trace_id is None
        assert posted == []


class TestRunBlockEnvironment:
    def test_run_block_records_the_environment_the_run_actually_used(self, monkeypatch):
        """The `run` block is provenance, so it must not name a different
        environment from the one the traces went to. Both sides default to
        `DEFAULT_ENVIRONMENT`; reading the raw env var with its own default
        made a credential-less run report "" while tracing used eval-local."""
        monkeypatch.delenv("LANGFUSE_TRACING_ENVIRONMENT", raising=False)
        assert (
            run_context.run_block("turn_decisions_abc_20260914T1500Z")["environment"]
            == run_context.DEFAULT_ENVIRONMENT
        )
