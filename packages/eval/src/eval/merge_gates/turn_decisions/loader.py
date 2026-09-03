"""LLM-probe YAML loader, and the schema a probe is validated against.

Probes live in ``fixtures/*.yaml``, one or more per file. Each becomes a
parametrised test case; a ``variations`` list expands into N+1 cases, the base
turns plus one per variation replacing the last user message.

These probes gate merges, so parsing either yields a valid probe or raises. A
misspelled key or a wrong type must not read as "no constraint requested".
"""

import warnings

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

_WARNED: set[str] = set()
"""Probe names already warned about — many test modules re-load the corpus."""

_STRICT = ConfigDict(extra="forbid", strict=True)
"""``extra="forbid"`` catches a misspelled key at any depth; ``strict`` stops a
wrong type being coerced across the boundary (``"false"`` to ``True``, a bare
string to a one-element list)."""


class ToolCallSpec(BaseModel):
    """A tool call scripted into an assistant turn (not one the model made)."""

    model_config = _STRICT

    name: str
    arguments: str = "{}"


class UserTurn(BaseModel):
    model_config = _STRICT

    role: Literal["user"]
    content: str


class AssistantTurn(BaseModel):
    model_config = _STRICT

    role: Literal["assistant"]
    # None is the scripted-tool-call shape: the assistant said nothing and
    # called a tool, which is how a fetch roundtrip is written.
    content: str | None = None
    tool_calls: list[ToolCallSpec] = Field(default_factory=list)


class ToolTurn(BaseModel):
    model_config = _STRICT

    role: Literal["tool"]
    content: str
    tool_call_name: str = ""


Turn = Annotated[UserTurn | AssistantTurn | ToolTurn, Field(discriminator="role")]
"""A scripted conversation turn. Discriminated on ``role``, so an unrecognised
role is a parse error rather than a turn silently dropped from the request."""


class JudgeSpec(BaseModel):
    """One yes/no rubric question put to the merge-gate judge."""

    model_config = _STRICT

    question: str
    expected: Literal["yes", "no"] = "yes"

    @model_validator(mode="before")
    @classmethod
    def _normalise_expected(cls, data: Any) -> Any:
        """YAML parses an unquoted ``yes`` as ``True``; map it back so the runner
        compares two strings in one vocabulary."""
        if isinstance(data, dict) and isinstance(data.get("expected"), bool):
            data = {**data, "expected": "yes" if data["expected"] else "no"}
        return data


class Probe(BaseModel):
    """One scripted conversation plus the assertions made about its next turn."""

    model_config = _STRICT

    # --- identity and documentation ---
    name: str
    # Read by nothing; both are for whoever opens the fixture next.
    dimension: str | None = None
    description: str | None = None

    # --- the scripted input ---
    turns: list[Turn]
    variations: list[str] = Field(default_factory=list)

    # --- tool assertions ---
    # Empty `expected_tools` asserts "no tool call" — but only when
    # `forbidden_tools` is also empty. With a ban declared, the ban is the
    # constraint and other calls are legitimate; three shipped probes rely on it.
    expected_tools: list[str] = Field(default_factory=list)
    exact_match: bool = False
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_tool_arguments: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # --- response assertions ---
    response_must_contain_any: list[str] = Field(default_factory=list)
    response_must_not_contain: list[str] = Field(default_factory=list)
    response_llm_judge: list[JudgeSpec] = Field(default_factory=list)

    # --- stability ---
    # None means "not declared", distinct from a declared 1: the runner falls
    # back to PROBE_SAMPLES / PROBE_PASS_THRESHOLD only when the probe is silent.
    samples: int | None = Field(default=None, ge=1)
    pass_threshold: int | None = Field(default=None, ge=1)

    # --- lifecycle ---
    quarantine: str | None = None
    tier: Literal["gate", "observe"] = "gate"
    """``gate`` blocks a merge; ``observe`` runs and reports without blocking —
    for a check that is worth watching but too stochastic or judge-dependent to
    attribute a red to a change. Validated here, not in the runner, which skips
    a quarantined probe before it would read the tier. Defaults to ``gate`` so
    probes predating this key are unchanged."""

    @model_validator(mode="after")
    def _check_quarantine_reason(self) -> "Probe":
        """A quarantine must say why — otherwise it is a deletion that still costs
        a file, with no record of what would bring the probe back."""
        if self.quarantine is not None and not self.quarantine.strip():
            raise ValueError(
                f"probe {self.name!r}: quarantine must be a non-empty reason string"
            )
        return self

    @model_validator(mode="after")
    def _warn_on_dead_exact_match(self) -> "Probe":
        """`exact_match` is never read when `expected_tools` is empty: the probe
        takes the "called nothing" path instead. Warned, not rejected, because
        ten shipped probes declare the pair."""
        if self.exact_match and not self.expected_tools and self.name not in _WARNED:
            # Once per probe per process; the corpus is re-loaded many times.
            _WARNED.add(self.name)
            warnings.warn(
                f"probe {self.name!r}: exact_match has no effect with an empty "
                f"expected_tools — that path asserts no tool was called",
                UserWarning,
                stacklevel=2,
            )
        return self

    @model_validator(mode="after")
    def _check_sampling(self) -> "Probe":
        """A declared threshold must be reachable — "3 of 2" was previously clamped
        to "2 of 2" in silence. Only checked when both are declared: a bare
        ``pass_threshold`` takes its sample count from ``PROBE_SAMPLES``."""
        if self.pass_threshold is None or self.samples is None:
            return self
        if self.pass_threshold > self.samples:
            raise ValueError(
                f"probe {self.name!r}: pass_threshold {self.pass_threshold} "
                f"exceeds samples {self.samples}"
            )
        return self


def load_probes(fixtures_dir: Path | str | None = None) -> list[Probe]:
    """Load and validate probes from every YAML file in ``fixtures_dir``.

    A probe with ``variations`` produces N+1 cases: the original ``turns`` plus
    one per variation, each replacing the last user turn's content.
    """
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR

    raw: list[Probe] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        for entry in yaml.safe_load(yaml_file.read_text()) or []:
            try:
                raw.append(Probe.model_validate(entry))
            except ValidationError as exc:
                name = entry.get("name", "<unnamed>") if isinstance(entry, dict) else ""
                raise ValueError(
                    f"{yaml_file.name}: probe {name!r} is not valid.\n{exc}"
                ) from exc

    expanded: list[Probe] = []
    for probe in raw:
        expanded.append(probe)
        for variation in probe.variations:
            variant = probe.model_copy(deep=True, update={"variations": []})
            for turn in reversed(variant.turns):
                if turn.role == "user":
                    turn.content = variation
                    break
            slug = variation[:40].replace(" ", "_").replace("/", "_")
            variant.name = f"{probe.name}::{slug}"
            expanded.append(variant)

    return expanded


def probe_ids(probes: list[Probe]) -> list[str]:
    """Return the list of probe names — used as pytest parametrise IDs."""
    return [p.name for p in probes]
