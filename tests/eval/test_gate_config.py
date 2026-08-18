"""`require_eval_config` — the merge gates must not report green when they ran nothing.

Missing credentials make a gate skip, which pytest prints as success. That is only
acceptable when the gate was swept up by a broader run; when the operator asked for
the gate by name (poe sets EVAL_GATE_REQUIRED=1) it must fail loudly instead.
"""

import pytest

from eval._shared.common import require_eval_config


def test_explicit_gate_run_without_credentials_raises(monkeypatch):
    monkeypatch.delenv("EVAL_MODEL", raising=False)
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    monkeypatch.setenv("EVAL_GATE_REQUIRED", "1")

    with pytest.raises(RuntimeError, match="EVAL_MODEL"):
        require_eval_config("turn_decisions")


def test_incidental_run_without_credentials_skips(monkeypatch):
    monkeypatch.delenv("EVAL_MODEL", raising=False)
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    monkeypatch.delenv("EVAL_GATE_REQUIRED", raising=False)

    with pytest.raises(pytest.skip.Exception, match="EVAL_MODEL"):
        require_eval_config("turn_decisions")


def test_configured_gate_runs(monkeypatch):
    monkeypatch.setenv("EVAL_MODEL", "gpt-5.6-luna")
    monkeypatch.setenv("EVAL_API_KEY", "sk-test")
    monkeypatch.setenv("EVAL_GATE_REQUIRED", "1")

    require_eval_config("turn_decisions")  # no skip, no raise


def test_partial_credentials_names_only_the_missing_one(monkeypatch):
    monkeypatch.setenv("EVAL_MODEL", "gpt-5.6-luna")
    monkeypatch.delenv("EVAL_API_KEY", raising=False)
    monkeypatch.setenv("EVAL_GATE_REQUIRED", "1")

    with pytest.raises(RuntimeError) as exc:
        require_eval_config("turn_decisions")
    assert "EVAL_API_KEY" in str(exc.value) and "EVAL_MODEL" not in str(exc.value)
