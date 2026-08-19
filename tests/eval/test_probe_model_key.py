"""`PROBE_MODEL_KEY` selects which `config/models.yaml` backend a probe runs on.

A merge gate must run exactly the backend it was told to run. Production's
`build_agent_llm()` fallback chain is deliberately not used here: a primary
failure answered by the local Ollama fallback would be scored as if the primary
had produced it. A key that is not in models.yaml must fail loudly rather than
quietly resolving to primary, which would recreate that same bug.
"""

import pytest

from eval.merge_gates.turn_decisions.helpers import resolve_probe_model_key


def test_defaults_to_primary_when_the_env_var_is_unset(monkeypatch):
    monkeypatch.delenv("PROBE_MODEL_KEY", raising=False)
    assert resolve_probe_model_key() == "primary"


def test_uses_the_declared_key_when_set(monkeypatch):
    monkeypatch.setenv("PROBE_MODEL_KEY", "fallback")
    assert resolve_probe_model_key() == "fallback"


def test_rejects_a_key_that_models_yaml_does_not_declare(monkeypatch):
    monkeypatch.setenv("PROBE_MODEL_KEY", "gpt9")
    with pytest.raises(ValueError, match="gpt9"):
        resolve_probe_model_key()


def test_rejects_a_models_yaml_block_that_is_not_a_voice_loop_llm(monkeypatch):
    """`stt` declares a `model:` but is a speech backend — building an LLM from
    it would produce a confusing runtime error instead of a config error."""
    monkeypatch.setenv("PROBE_MODEL_KEY", "stt")
    with pytest.raises(ValueError, match="stt"):
        resolve_probe_model_key()
