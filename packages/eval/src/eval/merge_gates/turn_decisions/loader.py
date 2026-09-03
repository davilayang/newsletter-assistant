"""LLM-probe YAML loader and the schema a probe is validated against.

Probes are defined as YAML files (one or more probes per file) under
``packages/eval/src/eval/merge_gates/turn_decisions/fixtures/``. Each YAML entry
becomes one parametrised test case; entries with a ``variations`` list expand
into N+1 cases (the base turns plus one per variation, replacing the last user
message).

**Why a schema rather than a dict.** These probes gate merges. The runner used
to read every field as ``probe.get(key)`` with a benign default, which made
absence indistinguishable from a typo and a wrong type indistinguishable from a
constraint. Four consequences, all measured against the shipped corpus:

* ``forbidden_tools: recall`` written as a bare string became ``set("recall")``
  — a set of *characters*, which no tool name can ever match. The ban could not
  fire and the probe reported green.
* ``exact_match: "false"`` is a non-empty string, so it read as truthy and
  silently *enabled* exact matching when the author wrote it to be off.
* ``expected_tools: recall`` iterated characters, so a *correct* call failed
  with ``expected tool(s) ['r','e','c','a','l','l']``.
* ``response_llm_judge[].expectedt`` sat one level down, where a top-level key
  check never looked, and silently read as ``"yes"`` — inverting the verdict the
  author asked for.

Parsing now either yields a valid probe or raises. Every model forbids unknown
fields and runs in strict mode, so no value is coerced across a type boundary.
"""

import warnings

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

_WARNED: set[str] = set()
"""Probe names already warned about, so an advisory is emitted once per
process rather than once per `load_probes` call across every test module."""

_STRICT = ConfigDict(extra="forbid", strict=True)
"""Applied to every model below.

``extra="forbid"`` is what catches a misspelled key at any depth. ``strict``
is what catches a wrong type: without it pydantic would coerce ``"false"`` to
``True`` and a bare string into a one-element list, which is the whole class of
defect this schema exists to remove.
"""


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
"""A scripted conversation turn.

Discriminated on ``role`` so an unrecognised role is a parse error. It used to
be dropped silently while building the request, which removed a scripted turn
from the conversation the probe believed it was sending.
"""


class JudgeSpec(BaseModel):
    """One yes/no rubric question put to the merge-gate judge."""

    model_config = _STRICT

    question: str
    expected: Literal["yes", "no"] = "yes"

    @model_validator(mode="before")
    @classmethod
    def _normalise_expected(cls, data: Any) -> Any:
        """Map YAML's bare ``yes``/``no`` to the judge's vocabulary.

        YAML 1.1 parses an unquoted ``yes`` as the boolean ``True``, so the
        author who writes the answer the way the question reads gets a bool.
        Normalising here rather than at assertion time keeps the runner
        comparing two strings that are already in the same vocabulary.
        """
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
    # Absent and empty mean the same thing, as they always have: the runner
    # treats a falsy `expected_tools` as "assert no tool call" — but only when
    # `forbidden_tools` is empty. With a ban declared, the ban IS the
    # constraint and any other call is legitimate; three shipped probes rely on
    # that, banning `ask_about_content` while leaving other calls free.
    expected_tools: list[str] = Field(default_factory=list)
    exact_match: bool = False
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_tool_arguments: dict[str, dict[str, Any]] = Field(default_factory=dict)

    # --- response assertions ---
    response_must_contain_any: list[str] = Field(default_factory=list)
    response_must_not_contain: list[str] = Field(default_factory=list)
    response_llm_judge: list[JudgeSpec] = Field(default_factory=list)

    # --- stability ---
    # None means "not declared", which is distinct from a declared 1: the
    # runner falls back to the PROBE_SAMPLES / PROBE_PASS_THRESHOLD env vars
    # only when the probe is silent.
    samples: int | None = Field(default=None, ge=1)
    pass_threshold: int | None = Field(default=None, ge=1)

    # --- lifecycle ---
    quarantine: str | None = None
    tier: Literal["gate", "observe"] = "gate"
    """``gate`` (default) or ``observe``.

    Two things decide where a check belongs: what its failure costs, and
    whether the check itself is trustworthy. ``gate`` is for a failure that is
    silent and harmful, asserted deterministically — tool identity, argument
    values, an exact forbidden string. ``observe`` is for a check worth watching
    that must not block a merge, either because it reads a stochastic behaviour
    or because it leans on an LLM judge whose verdict is not stable enough to
    attribute a red to a change.

    Validated here rather than in the runner: the runner skips a quarantined
    probe before it would read the tier, so a run-time check would let a
    quarantined probe carry a broken tier until the day someone un-quarantined
    it. Defaulting to ``gate`` keeps every probe written before this key
    behaving exactly as it did.
    """

    @model_validator(mode="after")
    def _check_quarantine_reason(self) -> "Probe":
        """A quarantine must say why.

        A silent quarantine is a deletion that still costs a file: the scenario
        stays in the corpus, stops running, and nothing records what would have
        to change for it to come back.
        """
        if self.quarantine is not None and not self.quarantine.strip():
            raise ValueError(
                f"probe {self.name!r}: quarantine must be a non-empty reason string"
            )
        return self

    @model_validator(mode="after")
    def _warn_on_dead_exact_match(self) -> "Probe":
        """`exact_match` does nothing when no tools are expected.

        The runner consults it only after finding `expected_tools` non-empty;
        with an empty list the probe takes the "called nothing" path instead
        and never reads the flag. Warned rather than rejected because ten
        shipped probes declare the pair and failing them would gain nothing
        this does not — but dead configuration that loads in silence is how a
        probe ends up asserting less than its author believes it does.
        """
        if self.exact_match and not self.expected_tools and self.name not in _WARNED:
            # Once per probe name per process. The corpus is re-loaded by many
            # test modules, and the same advisory repeated hundreds of times is
            # noise that buries the signal it exists to give.
            _WARNED.add(self.name)
            warnings.warn(
                f"probe {self.name!r}: exact_match has no effect when "
                f"expected_tools is empty — the probe asserts that no tool was "
                f"called, and exact_match is never read on that path",
                UserWarning,
                stacklevel=2,
            )
        return self

    @model_validator(mode="after")
    def _check_sampling(self) -> "Probe":
        """A declared threshold must be reachable within the declared samples.

        It was previously clamped in silence: a probe declaring "3 of 2 must
        pass" ran as "2 of 2" and its author was never told the bar had been
        lowered.

        Only checked when the probe declares both. A ``pass_threshold`` with no
        ``samples`` beside it is legitimate — the sample count then comes from
        the ``PROBE_SAMPLES`` environment variable, which is how a whole run is
        swept at a higher sample count without editing any fixture.
        """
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
