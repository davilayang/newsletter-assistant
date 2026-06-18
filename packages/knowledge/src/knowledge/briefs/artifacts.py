# src/knowledge/briefs/artifacts.py
# Operational-kind payload validators for brief_artifacts.
#
# Per ai-plannings/2026-06-10_mcp-exit-ramp-substrate.md §1.8 + §2.4,
# operational kinds (pr / finding / child_brief / voice_eval) carry typed
# payload schemas validated here at register_artifact write time.
# Decorative kinds (note / sketch / draft / arbitrary) accept open dicts.
#
# Schema extensions vs the plan: finding gains required `severity` and
# optional `evidence_uri`; pr gains optional `merged_at` and
# `merge_commit_sha`. Per Codex pass + data-engineer review.

from typing import Any

OPERATIONAL_KINDS: frozenset[str] = frozenset(
    {"pr", "finding", "child_brief", "voice_eval"}
)

_SEVERITY_VALUES: frozenset[str] = frozenset({"low", "med", "high"})
_VERDICT_VALUES: frozenset[str] = frozenset({"accurate", "partial", "inaccurate"})
_RELATIONSHIP_VALUES: frozenset[str] = frozenset(
    {"spawned-from", "refined", "superseded"}
)


class ArtifactPayloadError(ValueError):
    """Raised when an operational-kind payload fails schema validation."""


def _require_field(payload: dict, name: str, expected_type: type) -> None:
    if name not in payload:
        raise ArtifactPayloadError(f"missing required field: {name}")
    value = payload[name]
    if not isinstance(value, expected_type):
        raise ArtifactPayloadError(
            f"field {name!r} must be {expected_type.__name__}, got "
            f"{type(value).__name__}"
        )


def _validate_pr(payload: dict) -> None:
    _require_field(payload, "url", str)
    _require_field(payload, "branch", str)
    _require_field(payload, "repo", str)
    for opt in ("additions", "deletions"):
        if opt in payload and not isinstance(payload[opt], int):
            raise ArtifactPayloadError(f"field {opt!r} must be int")
    for opt in ("merged_at", "merge_commit_sha"):
        if opt in payload and not isinstance(payload[opt], str):
            raise ArtifactPayloadError(f"field {opt!r} must be str")


def _validate_finding(payload: dict) -> None:
    _require_field(payload, "path", str)
    _require_field(payload, "category", str)
    _require_field(payload, "summary", str)
    _require_field(payload, "severity", str)
    if payload["severity"] not in _SEVERITY_VALUES:
        raise ArtifactPayloadError(
            f"field 'severity' must be one of {sorted(_SEVERITY_VALUES)}"
        )
    if "evidence_uri" in payload and not isinstance(payload["evidence_uri"], str):
        raise ArtifactPayloadError("field 'evidence_uri' must be str")


def _validate_child_brief(payload: dict) -> None:
    _require_field(payload, "child_brief_id", str)
    _require_field(payload, "relationship", str)
    if payload["relationship"] not in _RELATIONSHIP_VALUES:
        raise ArtifactPayloadError(
            f"field 'relationship' must be one of {sorted(_RELATIONSHIP_VALUES)}"
        )


def _validate_voice_eval(payload: dict) -> None:
    _require_field(payload, "content_id", str)
    _require_field(payload, "extraction_prompt_label", str)
    _require_field(payload, "verdict", str)
    if payload["verdict"] not in _VERDICT_VALUES:
        raise ArtifactPayloadError(
            f"field 'verdict' must be one of {sorted(_VERDICT_VALUES)}"
        )
    _require_field(payload, "failure_modes", list)
    if not all(isinstance(x, str) for x in payload["failure_modes"]):
        raise ArtifactPayloadError("'failure_modes' must be list[str]")
    if payload["verdict"] != "accurate" and not payload["failure_modes"]:
        raise ArtifactPayloadError(
            "'failure_modes' must be non-empty when verdict is not 'accurate'"
        )
    _require_field(payload, "severity", str)
    if payload["severity"] not in _SEVERITY_VALUES:
        raise ArtifactPayloadError(
            f"field 'severity' must be one of {sorted(_SEVERITY_VALUES)}"
        )


_VALIDATORS: dict[str, Any] = {
    "pr": _validate_pr,
    "finding": _validate_finding,
    "child_brief": _validate_child_brief,
    "voice_eval": _validate_voice_eval,
}


def validate_artifact_payload(kind: str, payload: dict) -> None:
    """Validate an operational kind's payload against its schema.

    Decorative kinds (anything not in OPERATIONAL_KINDS) skip validation —
    callers may pass any dict.
    """
    validator = _VALIDATORS.get(kind)
    if validator is not None:
        validator(payload)
