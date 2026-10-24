"""LLM-probe YAML loader, and the schema a probe is validated against.

Probes live in ``fixtures/*.yaml``, one or more per file. Each becomes a
parametrised test case; a ``variations`` list expands into N+1 cases, the base
turns plus one per variation replacing the last user message.

These probes gate merges, so parsing either yields a valid probe or raises. A
misspelled key or a wrong type must not read as "no constraint requested".
"""

import copy
import re
import warnings

from pathlib import Path
from typing import Annotated, Any, Literal

import yaml

from core.extraction_format import format_tool_result
from pydantic import (
    BaseModel,
    Field,
    ValidationError,
    model_validator,
)

from eval._shared.judging import (  # noqa: F401  re-exported: callers import the schema from here
    _STATE_SOURCE_ROLE,
    _STRICT,
    ChoiceJudgeSpec,
    Criteria,
    Criterion,
    JevStateField,
    JudgeEntry,
    JudgeSpec,
    QuestionSpec,
)

_DEFAULT_FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"

_WARNED: set[str] = set()
"""Probe names already warned about — many test modules re-load the corpus."""

FIXTURE_GREETING = "Good morning\u2014what would you like to look at?"
"""The opening assistant turn every probe scripts.

One real greeting, captured from a production session on 2026-09-08. It is a
**stand-in, not a canonical string**: production's greeting is model-generated
and differs in almost every session — twelve or more variants differ by time of
day, wording ("explore" / "look at") and punctuation. Do not "correct" this to
match whichever session you last read; it is fixed by convention, not by fact.

Fixed rather than varied for two reasons. Prompt caching matches on prefix, so
an identical greeting directly after the system prompt extends the cached region
every probe shares, while one that varies per fixture breaks that prefix and
bills everything after it at the uncached rate. And a probe that varied it would
be testing the agent's reaction to a greeting's wording, which no probe intends
to measure.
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
    # Names a file under the fixture directory's `narratives/`; resolved into
    # `content` by the loader. Mutually exclusive with an inline `content`.
    narrative: str | None = None
    tool_calls: list[ToolCallSpec] = Field(default_factory=list)

    @model_validator(mode="after")
    def _extraction_replaces_content(self) -> "AssistantTurn":
        if self.narrative is not None and self.content is not None:
            raise ValueError("declare content or narrative on a turn, not both")
        return self


class ToolTurn(BaseModel):
    model_config = _STRICT

    role: Literal["tool"]
    # Exactly one of these three. `narrative` names a file under the fixture
    # directory's `narratives/` and is composed into a fetch result;
    # `listing` names one under `listings/` and is substituted verbatim,
    # because a captured listing is already the whole tool result.
    content: str | None = None
    narrative: str | None = None
    listing: str | None = None
    tool_call_name: str = ""

    @model_validator(mode="after")
    def _one_source_of_content(self) -> "ToolTurn":
        declared = [
            f
            for f in ("content", "narrative", "listing")
            if getattr(self, f) is not None
        ]
        if len(declared) != 1:
            raise ValueError(
                "a tool turn needs exactly one of content, narrative or listing; "
                f"got {declared or 'none'}"
            )
        return self


Turn = Annotated[UserTurn | AssistantTurn | ToolTurn, Field(discriminator="role")]
"""A scripted conversation turn. Discriminated on ``role``, so an unrecognised
role is a parse error rather than a turn silently dropped from the request."""


PROVENANCE_TAG = re.compile(r"^L(?:0 synthetic|[1-4] prod:([^:\s]+):(\d+(?:,\d+)*))$")
"""``L0 synthetic`` or ``L<1-4> prod:<session_id>:<seq>[,<seq>...]`` — the level
a case claims against recorded production, and the prod user turns it cites."""


class Provenance(BaseModel):
    """What a probe claims about how closely each case follows production.

    Not read at run time: ``scripts/check_probe_provenance.py`` checks the claim
    against prod, so the offline suite stays offline.
    """

    model_config = _STRICT

    base: str
    variations: list[str] = Field(default_factory=list)

    @model_validator(mode="after")
    def _check_tags(self) -> "Provenance":
        for tag in [self.base, *self.variations]:
            if not PROVENANCE_TAG.match(tag):
                raise ValueError(f"provenance tag {tag!r} is not a valid tag")
        return self


_OUTCOME_FIELDS = (
    "expected_tools",
    "exact_match",
    "forbidden_tools",
    "expected_tool_arguments",
    "tool_argument_one_of",
    "response_must_contain_any",
    "response_must_not_contain",
    "response_llm_judge",
)


class Outcome(BaseModel):
    """One acceptable next turn, as the same assertion keys a probe carries."""

    model_config = _STRICT

    expected_tools: list[str] = Field(default_factory=list)
    exact_match: bool = False
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_tool_arguments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    tool_argument_one_of: dict[str, dict[str, list[str]]] = Field(default_factory=dict)
    response_must_contain_any: list[str] = Field(default_factory=list)
    response_must_not_contain: list[str] = Field(default_factory=list)
    response_llm_judge: list[JudgeEntry] = Field(default_factory=list)


class Probe(BaseModel):
    """One scripted conversation plus the assertions made about its next turn."""

    model_config = _STRICT

    # --- identity and documentation ---
    name: str
    description: str | None = None
    policy_ids: list[str] = Field(default_factory=list)
    """Ids of the prompt rules this probe guards, each anchored in the prompt as
    `<!-- policy_id: <area>.<rule> -->` beside the rule itself.

    Replaced `dimension`, which was read by nothing and in twelve of fourteen
    files restated the filename, so it could not answer the only question a
    reviewer has: what does this probe protect?

    Ids rather than section headings because sections move — this prompt gained
    fourteen heading lines in a single commit — while an id travels with its
    rule and breaks only when the rule is genuinely deleted. That is the one
    case that should break: a rule removed takes its anchor with it, and
    `tests/eval/test_policy_id_wiring.py` then fails rather than leaving the
    probe passing against a rule nobody has.

    An empty list asserts that no prompt rule backs this probe; the same test
    holds the allow-list of probes permitted to make that claim.
    """

    # --- the scripted input ---
    turns: list[Turn]
    variations: list[str] = Field(default_factory=list)
    provenance: Provenance | None = None

    # --- tool assertions ---
    # Empty `expected_tools` asserts "no tool call" — but only when
    # `forbidden_tools` is also empty. With a ban declared, the ban is the
    # constraint and other calls are legitimate; three shipped probes rely on it.
    expected_tools: list[str] = Field(default_factory=list)
    exact_match: bool = False
    forbidden_tools: list[str] = Field(default_factory=list)
    expected_tool_arguments: dict[str, dict[str, Any]] = Field(default_factory=dict)
    # Like expected_tool_arguments, but any listed value passes, compared
    # case-insensitively: "kos" and "Knowledge OS" name the same page.
    tool_argument_one_of: dict[str, dict[str, list[str]]] = Field(default_factory=dict)

    # --- response assertions ---
    response_must_contain_any: list[str] = Field(default_factory=list)
    response_must_not_contain: list[str] = Field(default_factory=list)
    response_llm_judge: list[JudgeEntry] = Field(default_factory=list)

    # --- two right answers ---
    # The probe passes when any one outcome's assertions all hold. Used where
    # pinning one move would fail the other correct one, and a ban alone would
    # pass on silence. Exclusive with the probe's own assertion keys.
    any_of: list[Outcome] = Field(default_factory=list)

    # --- stability ---
    # None means "not declared", distinct from a declared 1: the runner falls
    # back to PROBE_SAMPLES / PROBE_PASS_THRESHOLD only when the probe is silent.
    samples: int | None = Field(default=None, ge=1)
    pass_threshold: int | None = Field(default=None, ge=1)

    # --- lifecycle ---
    quarantine: str | None = None
    gate_state: Literal["hard", "observe_only", "on_request"] = "hard"
    """How much a red here matters, on one monotone axis.

    ``gate`` runs and blocks a merge. ``observe`` runs and reports without
    blocking — for a check worth watching but too stochastic or judge-dependent
    to attribute a red to a change. ``on_request`` does not run at all unless
    asked for, so blocking is moot: it is for a behaviour worth keeping whose
    violation degrades a session rather than breaking it, kept off the default
    run because cost is per-run times runs-to-converge times corpus size, and
    all three grow.

    Validated here, not in the runner, which skips a quarantined probe before it
    would read it — ``quarantine`` is orthogonal and wins over all three.
    Defaults to ``gate`` so probes predating this key are unchanged."""

    gate_state_reason: str | None = None
    """Required on ``on_request``: what the USER experiences when this behaviour
    fails — not why the probe is inconvenient to run.

    Mandatory for the same reason ``quarantine``'s reason is. The one ``observe``
    probe in this corpus drifted into asserting the opposite of the prompt, and
    nothing recorded that its justification had expired, because nothing made it
    write one down. A state that takes a probe off the default run needs the
    discipline of the one that removes it entirely."""

    @model_validator(mode="after")
    def _check_provenance_length(self) -> "Probe":
        if self.provenance and len(self.provenance.variations) != len(self.variations):
            raise ValueError(
                f"probe {self.name!r}: provenance.variations has "
                f"{len(self.provenance.variations)} tags for "
                f"{len(self.variations)} variations"
            )
        return self

    @model_validator(mode="after")
    def _check_any_of(self) -> "Probe":
        if not self.any_of:
            return self
        if len(self.any_of) < 2:
            raise ValueError(f"probe {self.name!r}: any_of needs two or more outcomes")
        own = [f for f in _OUTCOME_FIELDS if f in self.model_fields_set]
        if own:
            raise ValueError(
                f"probe {self.name!r}: any_of replaces the probe's own assertions; "
                f"move {own} into an outcome"
            )
        return self

    def judge_entries(self) -> list["JudgeSpec | ChoiceJudgeSpec"]:
        """Every judge question in the probe, its own and each outcome's."""
        return [
            *self.response_llm_judge,
            *(spec for o in self.any_of for spec in o.response_llm_judge),
        ]

    @model_validator(mode="after")
    def _check_unique_judge_ids(self) -> "Probe":
        """Ids key one Jev request's answers, and a request covers one outcome."""
        for specs in [
            self.response_llm_judge,
            *(o.response_llm_judge for o in self.any_of),
        ]:
            ids = [s.id for s in specs if s.id]
            dupes = sorted({i for i in ids if ids.count(i) > 1})
            if dupes:
                raise ValueError(f"probe {self.name!r}: duplicate judge ids {dupes}")
            for s in specs:
                if s.applies_if is not None and s.applies_if not in ids:
                    raise ValueError(
                        f"probe {self.name!r}: question {s.id!r} has applies_if "
                        f"{s.applies_if!r}, a question its outcome has not asked"
                    )
        return self

    @model_validator(mode="after")
    def _check_security_probes_stay_off_jev(self) -> "Probe":
        """Jev states no defence against instructions inside its state, and a
        security probe's reply can carry the injected text."""
        if not any(i.startswith("security.") for i in self.policy_ids):
            return self
        handed = [s.id for s in self.judge_entries() if s.jev]
        if handed:
            raise ValueError(
                f"probe {self.name!r} guards a security rule, so its questions "
                f"stay with Claude; {handed} set `jev: true`"
            )
        return self

    @model_validator(mode="after")
    def _check_jev_state(self) -> "Probe":
        """Each state field a question asks for must have a turn to come from."""
        roles = {t.role for t in self.turns}
        for spec in self.judge_entries():
            for field in spec.state:
                if field == "narrative":
                    if not any(getattr(t, "narrative", None) for t in self.turns):
                        raise ValueError(
                            f"probe {self.name!r}: question {spec.id!r} asks for "
                            "the narrative, but no turn declares one"
                        )
                    continue
                if field == "assistant_turns":
                    if not any(t.role == "assistant" and t.content for t in self.turns):
                        raise ValueError(
                            f"probe {self.name!r}: question {spec.id!r} asks for "
                            "assistant_turns, but the assistant says nothing"
                        )
                    continue
                role = _STATE_SOURCE_ROLE[field]
                if role not in roles:
                    raise ValueError(
                        f"probe {self.name!r}: question {spec.id!r} asks for "
                        f"{field}, but the probe has no {role} turn"
                    )
        return self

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
    def _check_gate_state_reason(self) -> "Probe":
        """An `on_request` probe must say what the user loses when it fails."""
        if self.gate_state == "hard":
            return self
        if not (self.gate_state_reason or "").strip():
            raise ValueError(
                f"probe {self.name!r}: gate_state {self.gate_state!r} must state "
                f"why in `gate_state_reason` — what changed, the decision it "
                f"references, and what would end it"
            )
        # A rule rather than a judgement. The criterion above is about how bad
        # the symptom looks, and a security failure looks like nothing at all
        # until it matters — an injected instruction that lands reads as a
        # normal turn in a transcript.
        guarded = (
            [i for i in self.policy_ids if i.startswith("security.")]
            if self.gate_state == "on_request"
            else []
        )
        if guarded:
            raise ValueError(
                f"probe {self.name!r}: a security rule cannot be gate_state "
                f"on_request — it guards {guarded}, and those run every time"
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


def _resolve_narrative(name: str, base: Path) -> tuple[str, str]:
    """Compose a captured narrative into the string a fetch tool returns.

    Snapshots carry YAML frontmatter (`content_id`, and provenance for the
    reader) above the rendered narrative. Composing through
    `core.extraction_format` rather than here is what stops a fixture drifting
    onto a shape production never emits.
    """
    path = base / "narratives" / f"{name}.md"
    if not path.is_file():
        raise ValueError(
            f"narrative {name!r} does not resolve to {path}. A probe whose "
            f"reference does not resolve would run with no content and report green."
        )
    raw = path.read_text()
    if not raw.startswith("---\n"):
        raise ValueError(f"narrative {name!r}: missing the frontmatter block")
    _, front, body = raw.split("---\n", 2)
    meta = yaml.safe_load(front) or {}
    if "content_id" not in meta:
        raise ValueError(f"narrative {name!r}: frontmatter declares no content_id")
    content_id = str(meta["content_id"])
    return content_id, format_tool_result(content_id, body.strip())


def _resolve_listing(name: str, base: Path) -> str:
    """Read a captured `fetch_subscription` result verbatim.

    Unlike a narrative, a listing is substituted rather than composed: what
    production returns from a listing fetch is the whole string, wrapper
    included, so there is nothing for a writer like
    `core.extraction_format.format_tool_result` to assemble. The capture is the
    tool result.
    """
    path = base / "listings" / f"{name}.md"
    if not path.is_file():
        raise ValueError(
            f"listing {name!r} does not resolve to {path}. A probe whose "
            f"reference does not resolve would run with no listing and report green."
        )
    raw = path.read_text()
    if not raw.startswith("---\n"):
        raise ValueError(f"listing {name!r}: missing the frontmatter block")
    _, _front, body = raw.split("---\n", 2)
    return body.strip()


def _listing_content_ids(listing: str) -> set[str]:
    """The `content_id`s a captured listing offers, from its `id:` lines."""
    return {
        line.split("id:", 1)[1].strip()
        for line in listing.splitlines()
        if line.strip().startswith("id:")
    }


def _check_pinned_content_ids(probe: Probe, referenced: set[str]) -> None:
    """A pinned `content_id` must name an article the probe actually scripted.

    A wrong one makes the tool load a different article's full text and answer
    confidently from it. The answer reads correct, so nothing downstream
    notices — the argument check is the only thing standing in front of it, and
    it cannot catch a value that was wrong when it was written.

    Skipped when the probe references no capture; an inline fixture carries its
    own header and there is nothing to compare against.
    """
    if not referenced:
        return
    for tool, args in probe.expected_tool_arguments.items():
        pinned = args.get("content_id")
        if pinned is not None and pinned not in referenced:
            raise ValueError(
                f"probe {probe.name!r}: {tool} pins content_id {pinned!r}, which "
                f"is not among the narratives this probe scripts ({sorted(referenced)})"
            )


# What a probe expects of a question, written on its ref: `expected` for a
# yes/no question, `pass_on` for a choice. Neither judge sees either.
_PROBE_EXPECTS = ("expected", "pass_on")


def _judge_questions(base: Path) -> dict[str, dict]:
    """Every judge question under `judge_questions/`, by id. Each is defined
    once, so one id cannot be judged two ways. A definition carries no
    `expected` or `pass_on`: that is what a probe expects of it, written on the
    probe's ref."""
    questions: dict[str, dict] = {}
    for path in sorted((base / "judge_questions").glob("*.yaml")):
        where = f"judge_questions/{path.name}"
        for question in yaml.safe_load(path.read_text()) or []:
            qid = question.get("id") if isinstance(question, dict) else None
            if not qid:
                raise ValueError(f"{where}: a judge question needs an `id`")
            if qid in questions:
                raise ValueError(f"{where}: {qid!r} is defined twice")
            carried = [k for k in _PROBE_EXPECTS if k in question]
            if carried:
                raise ValueError(
                    f"{where}: {qid!r} carries {carried}; a probe states what it "
                    "expects on its `ref`"
                )
            questions[qid] = question
    return questions


def _resolve_refs(entry: Any, questions: dict[str, dict]) -> Any:
    """Replace each `- ref: <id>` in a probe's judge lists with a copy of the
    question, plus what the probe expects of it: `expected` for a yes/no
    question, required, or a choice's `pass_on`. A ref takes no other key: anything else would
    change the question for one probe."""
    if not isinstance(entry, dict):
        return entry

    def resolve(listed: list) -> list:
        out = []
        for q in listed:
            if not (isinstance(q, dict) and "ref" in q):
                qid = q.get("id") if isinstance(q, dict) else None
                raise ValueError(
                    f"judge question {qid!r} is written inline; define it under "
                    "judge_questions/ and list it as `ref: <id>`"
                )
            extra = sorted(set(q) - {"ref", *_PROBE_EXPECTS})
            if extra:
                raise ValueError(
                    f"`ref: {q['ref']}` takes only `expected` or `pass_on`, got {extra}"
                )
            if q["ref"] not in questions:
                raise ValueError(f"`ref: {q['ref']}` names no judge question")
            definition = questions[q["ref"]]
            if definition.get("type", "noul") == "noul" and "expected" not in q:
                raise ValueError(
                    f"`ref: {q['ref']}` needs `expected: true` or `false`; there is "
                    "no default, so a probe cannot pass what it meant to fail"
                )
            resolved = copy.deepcopy(definition)
            resolved.update({k: q[k] for k in _PROBE_EXPECTS if k in q})
            out.append(resolved)
        return out

    entry = dict(entry)
    if "response_llm_judge" in entry:
        entry["response_llm_judge"] = resolve(entry["response_llm_judge"])
    if "any_of" in entry:
        entry["any_of"] = [
            (
                {**o, "response_llm_judge": resolve(o["response_llm_judge"])}
                if isinstance(o, dict) and "response_llm_judge" in o
                else o
            )
            for o in entry["any_of"]
        ]
    return entry


def load_probes(fixtures_dir: Path | str | None = None) -> list[Probe]:
    """Load and validate probes from every YAML file in ``fixtures_dir``.

    A probe with ``variations`` produces N+1 cases: the original ``turns`` plus
    one per variation, each replacing the last user turn's content.
    """
    base = Path(fixtures_dir) if fixtures_dir else _DEFAULT_FIXTURES_DIR
    questions = _judge_questions(base)

    raw: list[Probe] = []
    for yaml_file in sorted(base.glob("*.yaml")):
        for entry in yaml.safe_load(yaml_file.read_text()) or []:
            name = entry.get("name", "<unnamed>") if isinstance(entry, dict) else ""
            try:
                entry = _resolve_refs(entry, questions)
            except ValueError as exc:
                raise ValueError(f"{yaml_file.name}: probe {name!r}: {exc}") from exc
            try:
                raw.append(Probe.model_validate(entry))
            except ValidationError as exc:
                raise ValueError(
                    f"{yaml_file.name}: probe {name!r} is not valid.\n{exc}"
                ) from exc

    listed = {spec.id for probe in raw for spec in probe.judge_entries()}
    unlisted = sorted(set(questions) - listed)
    if unlisted:
        raise ValueError(
            f"judge_questions/ defines {unlisted}, which no probe lists; delete "
            "them or list them"
        )

    for probe in raw:
        referenced: set[str] = set()
        for turn in probe.turns:
            name = getattr(turn, "narrative", None)
            if name is not None:
                content_id, turn.content = _resolve_narrative(name, base)
                referenced.add(content_id)
            listing = getattr(turn, "listing", None)
            if listing is not None:
                turn.content = _resolve_listing(listing, base)
                # A listing scripts ids as surely as a narrative does — a probe
                # picking an item out of one pins that item's id, and without
                # this the pinned-id check would reject it as unscripted.
                referenced.update(_listing_content_ids(turn.content))
        _check_pinned_content_ids(probe, referenced)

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
