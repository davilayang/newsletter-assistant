"""Unit tests for N-sample stability config + threshold semantics in turn_decisions."""


from eval.merge_gates.turn_decisions.runner import _resolve_sample_config


def _probe(**fields):
    """Build a valid Probe carrying only the fields under test."""
    from eval.merge_gates.turn_decisions.loader import Probe

    return Probe.model_validate(
        {"name": "p", "turns": [{"role": "user", "content": "hi"}], **fields}
    )


def test_default_is_single_sample(monkeypatch) -> None:
    """No probe YAML, no env → samples=1, threshold=1 (back-compat)."""
    monkeypatch.delenv("PROBE_SAMPLES", raising=False)
    monkeypatch.delenv("PROBE_PASS_THRESHOLD", raising=False)
    samples, threshold = _resolve_sample_config(_probe())
    assert samples == 1
    assert threshold == 1


def test_env_var_drives_sample_count(monkeypatch) -> None:
    """PROBE_SAMPLES=3 with no YAML override → samples=3, threshold=3 (strict)."""
    monkeypatch.setenv("PROBE_SAMPLES", "3")
    monkeypatch.delenv("PROBE_PASS_THRESHOLD", raising=False)
    samples, threshold = _resolve_sample_config(_probe())
    assert samples == 3
    assert threshold == 3


def test_yaml_overrides_env(monkeypatch) -> None:
    """Probe YAML samples: 5 wins over PROBE_SAMPLES=2."""
    monkeypatch.setenv("PROBE_SAMPLES", "2")
    samples, threshold = _resolve_sample_config(_probe(samples=5))
    assert samples == 5
    assert threshold == 5


def test_threshold_can_relax_to_majority(monkeypatch) -> None:
    """samples=3, pass_threshold=2 → tolerate one flake."""
    monkeypatch.setenv("PROBE_SAMPLES", "3")
    monkeypatch.setenv("PROBE_PASS_THRESHOLD", "2")
    samples, threshold = _resolve_sample_config(_probe())
    assert samples == 3
    assert threshold == 2


def test_threshold_clamped_to_samples(monkeypatch) -> None:
    """pass_threshold > samples is clamped down — silent over-threshold avoided."""
    monkeypatch.setenv("PROBE_SAMPLES", "3")
    monkeypatch.setenv("PROBE_PASS_THRESHOLD", "99")
    samples, threshold = _resolve_sample_config(_probe())
    assert threshold == 3


def test_samples_floor_at_one(monkeypatch) -> None:
    """samples=0 or negative → coerced to 1 (defensive against bad config)."""
    monkeypatch.setenv("PROBE_SAMPLES", "0")
    samples, _ = _resolve_sample_config(_probe())
    assert samples == 1


def test_yaml_threshold_overrides_env_threshold(monkeypatch) -> None:
    """Probe YAML pass_threshold beats PROBE_PASS_THRESHOLD env."""
    monkeypatch.setenv("PROBE_SAMPLES", "5")
    monkeypatch.setenv("PROBE_PASS_THRESHOLD", "5")
    samples, threshold = _resolve_sample_config(_probe(pass_threshold=3))
    assert samples == 5
    assert threshold == 3
