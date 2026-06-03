# tests/core/test_extraction_schema_drift.py
"""Cross-repo drift detection for the three-call extraction schemas.

`tests/core/fixtures/extraction_payload_v1.json` exists in BOTH this repo
and knowledge-pipeline (at `tests/domains/extraction/fixtures/extraction_payload_v1.json`)
with identical bytes. Each repo deserialises the fixture via its LOCAL
`ExtractionPayload` model. Any field rename, type change, or removed
required field on one side surfaces as a failing drift test on the other.

When evolving the schema:
- Add fields with safe defaults → no fixture change needed (existing
  fixture still parses).
- Rename/remove a field → coordinated cross-repo PR; both sides update
  the fixture together. Drift test catches one-sided changes.
- Major version bump → add `extraction_payload_v2.json` alongside v1
  (additive convention — v1 keeps the backward-compat read path tested).
"""

import json

from pathlib import Path

from core.extraction.schemas import ExtractionPayload

FIXTURE_PATH = Path(__file__).parent / "fixtures" / "extraction_payload_v1.json"


def test_pinned_fixture_deserialises_via_local_schema():
    """The pinned fixture must parse through the local ExtractionPayload.

    If this fails after a schema change, kp's fixture has diverged or the
    NA-side rename wasn't mirrored on kp's side (or vice versa).
    """
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    payload = ExtractionPayload.model_validate_json(raw)

    assert payload.narrative_md
    assert payload.topic_card.extracted_title
    assert payload.topic_card.core_mechanism
    assert payload.topic_card.best_example
    assert payload.topic_card.transferable_pattern
    assert payload.topic_card.main_tension
    assert 4 <= len(payload.followups.questions) <= 6


def test_pinned_fixture_roundtrip_preserves_shape():
    """Loading + re-dumping the fixture must not lose or rename any field.

    This catches the case where the local model silently drops an
    extra field (`extra='ignore'` is pydantic's default — a renamed field
    on one side parses as `extra` and gets dropped on roundtrip).
    """
    raw = FIXTURE_PATH.read_text(encoding="utf-8")
    fixture_dict = json.loads(raw)
    parsed = ExtractionPayload.model_validate_json(raw)
    redumped = json.loads(parsed.model_dump_json())

    # Top-level keys must match exactly.
    assert set(redumped.keys()) == set(fixture_dict.keys())
    # Topic card keys (including optional ones present in fixture).
    assert set(redumped["topic_card"].keys()) == set(fixture_dict["topic_card"].keys())
    # Followups questions list preserved verbatim.
    assert redumped["followups"]["questions"] == fixture_dict["followups"]["questions"]
