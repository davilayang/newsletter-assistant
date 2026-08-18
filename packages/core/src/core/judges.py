"""Judge registry — which model grades a given surface's output.

Judges are declared in the `judges:` block of config/models.yaml, keyed by the
eval category that consumes them. Two reasons they live there rather than as
constants in each module: "what judges the merge gates?" gets one answer
instead of four, and the independence guard can compare a judge against the
subject model in the same loaded document.

This lives in `core` rather than `eval` because the runtime session scorers
(`core.verification`) need it too, and `core` must never import from `eval`.
"""

import os

from dataclasses import dataclass
from typing import Any

from core.config_loaders import load_models


@dataclass(frozen=True)
class JudgeSpec:
    model: str
    provider: str


def resolve_judge(role: str) -> JudgeSpec:
    """Return the judge declared for `role` (e.g. "merge_gates").

    Nested roles are addressed with a dot: "ab_tests.primary".

    `EVAL_JUDGE_MODEL` overrides the declared model for ad-hoc local runs. It
    is deliberately NOT `EVAL_MODEL`: that variable doubles as the "eval
    credentials are present" flag the pytest shims check, and is normally set
    to the production model — so overloading it would make the natural config
    collide with the subject on every run.

    The independence guard applies to whatever wins, override included: an
    override is exactly how a judge silently became its own subject before
    this existed.
    """
    models = load_models()
    node: Any = models.get("judges", {})
    for part in role.split("."):
        node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            raise ValueError(f"no judge declared for role {role!r} in models.yaml")

    model = os.getenv("EVAL_JUDGE_MODEL") or node["model"]
    subject = (models.get("primary") or {}).get("model")
    if subject and model == subject:
        raise ValueError(
            f"judge for role {role!r} resolves to {model!r}, which is also the "
            f"subject model in models.yaml — a model must not grade its own "
            f"output. Pick a different family, or unset EVAL_JUDGE_MODEL."
        )
    return JudgeSpec(model=model, provider=node["provider"])
