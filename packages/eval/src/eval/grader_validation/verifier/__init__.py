"""Verifier benchmark suite — offline baseline harness for the lexical
grounding check.

The `ask_about_content` tool is observe-only in production (it always narrates
and traces statements/indices; no in-tool gate). The old lexical check
(`verify_grounding → render_verified_reply`) is reparked here in
`lexical_baseline.py`: this suite runs it against real content + a real
sub-agent and scores the rendered outcome per-item against a hand-labelled
golden set, measuring the lexical baseline's precision/recall so a future
semantic gate can be raced against it. It no longer gates any live component.

Unlike the extraction suite (script-driven A/B workbench), this suite is
pytest-driven (`poe test-verifier`, `verifier` marker) but reports metrics
rather than hard-asserting a release threshold.
"""
