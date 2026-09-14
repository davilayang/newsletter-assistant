"""Run identity and per-probe tracing for merge-gate runs.

Two jobs, one concept — "what identifies and observes this eval run":

**Identity.** `make_run_id(surface)` mints the single string that joins the
three places a gate run is recorded: the Langfuse session id, the
`results/<run_id>.json` report, and the Notion "Knowledge OS — Eval Runs" row.
Before it existed nothing joined them — the JSON filename carried a model name
and a timestamp but no commit, so a Langfuse session could not be traced back
to the report that says which probe actually failed.

**Observation.** `probe_trace(name)` opens one OTel root span per probe so the
LLM spans LiveKit auto-instruments nest under it, and posts a `gate_pass` score
(1/0) against that span's own trace when the probe ends.

Everything here is best-effort: **tracing must never be able to fail a gate.**
A missing key, a broken exporter, or a network failure leaves the probe's
pass/fail exactly as the assertions decided it.

This module must not import `agent` — `newsletter-agent` already depends on
`newsletter-eval`, so that edge would be a cycle. The Langfuse client lives in
`agent.tracing`, so the test layer (`tests/agent/conftest.py`, which may import
both) injects the score sink via `register_score_sink`.

Also runnable as a script, which is how the poe tasks get the id:
``python -m eval._shared.run_context turn_decisions``
"""

import contextlib
import logging
import os
import subprocess

from contextvars import ContextVar
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

_current_trace_name: ContextVar[str | None] = ContextVar(
    "eval_current_trace_name", default=None
)
_score_sink = None

# Where a gate run's traces land when LANGFUSE_TRACING_ENVIRONMENT is unset.
# Defined here rather than at each call site: the `run` block records it as
# provenance and the tracing init consumes it, so two independent defaults
# would let a report name an environment the run did not use.
DEFAULT_ENVIRONMENT = "eval-local"


# --- Run identity ---------------------------------------------------------


def _short_sha() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--short", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except Exception:
        return "nosha"


def _is_dirty(cwd=None) -> bool:
    """True when the working tree differs from HEAD in any way.

    `git status --porcelain`, not `git diff --quiet`: the latter exits 0 on a
    staged-only change and on untracked files, so it would report a run clean
    that was not — and the whole point of the `-dirty` marker is that a bare
    sha must never claim a run reflects a commit it did not.
    """
    try:
        out = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=cwd,
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    except Exception:
        return False
    return bool(out.strip())


def make_run_id(surface: str) -> str:
    """`<surface>_<short-sha>[-dirty]_<UTC compact>`, or an inherited id.

    `surface` is the eval surface the poe task runs (`turn_decisions`,
    `run_effects`) — each task names its own. An `EVAL_RUN_ID` already in the
    environment wins, so a wrapper running both halves of the gate puts them in
    one Langfuse session.
    """
    if inherited := os.getenv("EVAL_RUN_ID", "").strip():
        return inherited
    dirty = "-dirty" if _is_dirty() else ""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%MZ")
    return f"{surface}_{_short_sha()}{dirty}_{stamp}"


def run_block(run_id: str) -> dict:
    """The `run` block stamped into `results/<run_id>.json`.

    Self-describing provenance for a report read months later: which commit,
    which branch, whether the tree was clean, which prompt and model answered.
    The resolved model comes from `config/models.yaml` — the file production
    reads — not from `EVAL_MODEL`, which gates whether the suite runs at all
    and does not pick a model.
    """
    return {
        "run_id": run_id,
        "sha": _short_sha(),
        "dirty": _is_dirty(),
        "branch": _branch(),
        "environment": os.getenv("LANGFUSE_TRACING_ENVIRONMENT", DEFAULT_ENVIRONMENT),
        "prompt_label": _setting("main_agent_prompt_label"),
        "model": _resolved_model(),
    }


def _branch() -> str:
    try:
        return subprocess.run(
            ["git", "rev-parse", "--abbrev-ref", "HEAD"],
            capture_output=True,
            text=True,
            check=True,
        ).stdout.strip()
    except Exception:
        return "unknown"


def _setting(name: str) -> str:
    try:
        from core.config import settings

        return str(getattr(settings, name, ""))
    except Exception:
        return ""


def _resolved_model() -> str:
    try:
        from core.config_loaders import load_models

        return str(load_models().get("primary", {}).get("model", ""))
    except Exception:
        return ""


# --- Per-probe tracing ----------------------------------------------------


def register_score_sink(sink) -> None:
    """Register the callable that posts a score. See the module docstring for
    why the eval package cannot reach `agent.tracing` itself."""
    global _score_sink
    _score_sink = sink


def current_trace_name() -> str | None:
    """The probe currently in flight, or None between probes.

    Handed to `agent.tracing.init_for_eval` as its `trace_name_provider`: the
    span processor stamps the trace name on EVERY span, so without this every
    eval trace would be labelled "voice_session".
    """
    return _current_trace_name.get()


class Probe:
    """Outcome recorder for one probe's root span."""

    def __init__(self, trace_id: str | None):
        self.trace_id = trace_id
        self.score: float | None = 1.0

    def record(self, excinfo) -> None:
        """Note the probe's outcome from a pytest `(type, value, tb)` triple.

        A pytest skip or xfail measured nothing, so it gets no score at all —
        scoring it 0 would count a rate-limited or quarantined probe as a
        regression, and scoring it 1 would hide one.

        The discriminator is `Exception` vs bare `BaseException`: pytest's
        `Skipped` / `XFailed` derive straight from `BaseException`, while every
        real probe failure (`AssertionError`, a transport error) is an
        `Exception`. Matching on the class name or module does not work —
        pytest rewrites `Skipped.__module__` to "builtins".
        """
        if excinfo is None:
            return
        self.score = 0.0 if issubclass(excinfo[0], Exception) else None


@contextlib.contextmanager
def probe_trace(name: str):
    """Open a root span named for the probe, then post its `gate_pass` score.

    The ordering is fixed and load-bearing: the span must END before the score
    is posted, because the flush the sink performs only drains spans that have
    already ended. So the post happens after the inner `with` has exited.

    The trace id is this span's own, never `agent.tracing.get_trace_id()` —
    that global is captured once from the first root span, so every probe's
    score would land on the first probe's trace.

    With no tracer provider installed the OTel default hands back an invalid
    span context (trace id 0), which yields no trace id and so no score.
    """
    from opentelemetry import trace as otel_trace

    token = _current_trace_name.set(name)
    probe = Probe(None)
    try:
        tracer = otel_trace.get_tracer("newsletter-eval")
        with tracer.start_as_current_span(name) as span:
            ctx = span.get_span_context()
            if ctx and ctx.trace_id:
                probe.trace_id = format(ctx.trace_id, "032x")
            yield probe
    finally:
        _current_trace_name.reset(token)
        _post_gate_pass(probe)


def _post_gate_pass(probe: Probe) -> None:
    if _score_sink is None or probe.trace_id is None or probe.score is None:
        return
    try:
        _score_sink(trace_id=probe.trace_id, name="gate_pass", value=probe.score)
    except Exception:
        logger.debug("Failed to post gate_pass score", exc_info=True)


if __name__ == "__main__":  # pragma: no cover — the poe tasks' entry point
    import sys

    print(make_run_id(sys.argv[1] if len(sys.argv) > 1 else "eval"))
