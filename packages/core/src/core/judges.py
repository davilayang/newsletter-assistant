"""Judge registry — which model grades a given surface's output.

Judges are declared in the `judges:` block of config/models.yaml, keyed by the
eval category that consumes them. Two reasons they live there rather than as
constants in each module: "what judges the merge gates?" gets one answer
instead of four, and the independence guard can compare a judge against the
subject models in the same loaded document.

This lives in `core` rather than `eval` because the runtime session scorers
(`core.verification`) need it too, and `core` must never import from `eval`.
"""

import os

from dataclasses import dataclass
from typing import Any

from core.config_loaders import load_models

PROVIDERS = frozenset({"openai", "anthropic"})

# Roles whose whole point is comparing two judge families against each other.
# A single global override applied to both would collapse the comparison to one
# family without changing any declaration — silently answering the question the
# pair exists to ask.
_OVERRIDE_EXEMPT = ("ab_tests.",)


@dataclass(frozen=True)
class JudgeSpec:
    model: str
    provider: str


def subject_models() -> set[str]:
    """Every model that can produce output an eval grades.

    Not just `primary`: `ask_about_content` — the subject of the
    answer_faithfulness gate — runs on `sub_agent_primary`, so a judge equal to
    that is self-judging just as surely.
    """
    models = load_models()
    out = set()
    for key in ("primary", "sub_agent_primary"):
        model = (models.get(key) or {}).get("model")
        if model:
            out.add(model)
    return out


def resolve_judge(role: str) -> JudgeSpec:
    """Return the judge declared for `role` (e.g. "merge_gates").

    Nested roles are addressed with a dot: "ab_tests.primary".

    `EVAL_JUDGE_MODEL` overrides the declared model for ad-hoc local runs, with
    `EVAL_JUDGE_PROVIDER` alongside it when the override crosses providers —
    changing the model without the provider would dispatch an OpenAI model
    through the Anthropic SDK. The override does not apply to the `ab_tests`
    pair (see `_OVERRIDE_EXEMPT`).

    It is deliberately NOT `EVAL_MODEL`: that variable doubles as the "eval
    credentials are present" flag the pytest shims check, and is normally set to
    the production model — so overloading it would make the natural config
    collide with the subject on every run.

    Raises ValueError when the role is undeclared, malformed, names an unknown
    provider, or resolves to a model that is also a subject. The guard applies
    to the override too: an override is exactly how a judge silently became its
    own subject before this existed.
    """
    node: Any = load_models().get("judges", {})
    for part in role.split("."):
        node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            raise ValueError(f"no judge declared for role {role!r} in models.yaml")

    if not isinstance(node, dict) or not node.get("model") or not node.get("provider"):
        raise ValueError(
            f"judge for role {role!r} is malformed: needs both `model` and "
            f"`provider`, got {node!r}"
        )

    model, provider = node["model"], node["provider"]
    if not role.startswith(_OVERRIDE_EXEMPT):
        override = os.getenv("EVAL_JUDGE_MODEL")
        if override:
            model = override
            provider = os.getenv("EVAL_JUDGE_PROVIDER") or provider

    if provider not in PROVIDERS:
        raise ValueError(
            f"judge for role {role!r} names unknown provider {provider!r}; "
            f"expected one of {sorted(PROVIDERS)}"
        )

    assert_not_subject(model, role)
    return JudgeSpec(model=model, provider=provider)


def assert_not_subject(model: str, role: str = "explicit override") -> None:
    """Refuse a judge that is also a model being graded.

    Exposed separately so call sites taking an explicit `model=` argument —
    which bypass `resolve_judge` entirely — can still be held to the rule.
    """
    subjects = subject_models()
    if model in subjects:
        raise ValueError(
            f"judge for {role} resolves to {model!r}, which is also a subject "
            f"model in models.yaml ({sorted(subjects)}) — a model must not "
            f"grade its own output. Pick a different family, or unset "
            f"EVAL_JUDGE_MODEL."
        )
