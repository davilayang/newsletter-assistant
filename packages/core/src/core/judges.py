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

PROVIDERS = frozenset({"openai", "anthropic", "typesafe"})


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

    A dotted role walks nested declarations. A `judges` list resolves to its
    last judge; "role.first" to its first, when there are two or more.

    `EVAL_JUDGE_MODEL` overrides the declared model (a list's last judge only)
    for ad-hoc local runs, with
    `EVAL_JUDGE_PROVIDER` alongside it when the override crosses providers —
    changing the model without the provider would dispatch an OpenAI model
    through the Anthropic SDK.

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
    hands_on = False
    for part in role.split("."):
        listed = node.get("judges") if isinstance(node, dict) else None
        if listed is not None:
            _check_judge_list(role, listed)
        if part == "first" and isinstance(listed, list):
            node = listed[0] if len(listed) > 1 else None
            hands_on = True
        else:
            node = node.get(part) if isinstance(node, dict) else None
        if node is None:
            raise ValueError(f"no judge declared for role {role!r} in models.yaml")

    if isinstance(node, dict) and "judges" in node:
        _check_judge_list(role, node["judges"])
        node = node["judges"][-1]

    if not isinstance(node, dict) or not node.get("model") or not node.get("provider"):
        raise ValueError(
            f"judge for role {role!r} is malformed: needs both `model` and "
            f"`provider`, got {node!r}"
        )

    model, provider = node["model"], node["provider"]
    override = None if hands_on else os.getenv("EVAL_JUDGE_MODEL")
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


TEXT_PROVIDERS = frozenset({"openai", "anthropic"})


def _check_judge_list(role: str, judges: Any) -> None:
    """The last judge answers in text with nothing to hand on to; every earlier
    one needs `thresholds`; none may be a subject model."""
    if not isinstance(judges, list) or not judges:
        raise ValueError(f"`judges` for role {role!r} must be a non-empty list")
    last = judges[-1]
    if last.get("provider") not in TEXT_PROVIDERS or "thresholds" in last:
        raise ValueError(
            f"the last judge for role {role!r} must be a text judge "
            f"({sorted(TEXT_PROVIDERS)}) with no `thresholds`, got {last!r}"
        )
    for judge in judges:
        if judge.get("model"):
            assert_not_subject(judge["model"], role)
    for judge in judges[:-1]:
        t = judge.get("thresholds")
        if not (
            isinstance(t, dict)
            and isinstance(t.get("fail"), (int, float))
            and isinstance(t.get("pass"), (int, float))
            and 0 <= t["fail"] < t["pass"] <= 1
        ):
            raise ValueError(
                f"judge {judge.get('model')!r} for role {role!r} hands questions on, "
                "so it needs `thresholds` with 0 <= fail < pass <= 1, got "
                f"{t!r}"
            )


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
