"""Verifier benchmark suite — standing offline gate for the `ask_about_content`
in-tool grounding verifier.

Runs the real production verifier (`build_citable_units → call_structured →
verify_grounding → render_verified_reply`) against real content + a real
sub-agent, and scores the rendered outcome per-item against a hand-labelled
golden set. This is the release gate for enabling `ASK_ABOUT_CONTENT_VERIFY`.

Unlike the extraction suite (script-driven A/B workbench), this suite is
pytest-driven (`poe test-verifier`, `verifier` marker) because it is a
red/green release gate that must fail CI, not an exploratory A/B.
"""
