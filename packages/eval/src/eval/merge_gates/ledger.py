"""The probe ledger for `main_agent` — which of its rules each probe guards, and
which are guarded by nothing.

**One ledger per PROMPT, never one per surface.** The thing being covered is a
prompt's rules; a gate is only one way to guard them. Splitting per surface would
recreate the defect this module exists to catch — a rule guarded on one surface
reads `probes: {}` in the other surface's ledger, and knowing the truth needs a
cross-reference nobody performs. It would also turn a fixture moving between
surfaces, which happens, from a one-line diff in the file column into a deletion
here and an addition there: two diffs that must be read together to see nothing
was lost.

Lives at `merge_gates/` rather than inside `turn_decisions/` because both gates
feed it. `main_agent` is the only prompt family carrying `policy_id` anchors
today, so it is the only ledger; the file is resolved from the DEFAULT label via
`core.prompts.prompt_path(..., "current")` rather than named here, so a label
bump moves it without an edit; a second anchored family gets its own file, and
GitHub issue #536 moves both under a per-subject directory.

Answers one question nothing else in this package can: **is every rule that had
a guard still guarded?** The three shape tests check the probes that *exist*;
`test_policy_id_wiring` checks that the ids a probe *names* resolve. None of them
notices a probe disappearing — on 2026-09-11 one was deleted by a bad text slice
and all 1512 tests passed, found only by a hand-run count.

The rendered file is committed and diffed by `tests/eval/test_probe_ledger.py`.
Nobody hand-edits it. A diff means the corpus changed, and approving the diff is
where that change gets noticed — the same pattern as `poe schema-check` against
`docs/schema/*.dbml`, and as the shrink-only allow-lists in the shape tests.

Deliberately thin. What a probe catches, why a case is phrased oddly, which
absence it turns on — that stays in the fixture's `description`, next to the
thing it describes. The file name here is the pointer; searching the probe name
is the lookup. Two copies of one fact is how this category's README went stale
twice.
"""

import re

from pathlib import Path
from typing import Any

import yaml

from core.prompts import prompt_path

from eval.merge_gates.run_effects.loader import (
    _DEFAULT_FIXTURES_DIR as _STEP_SEQUENCE_FIXTURES,
)
from eval.merge_gates.turn_decisions.loader import _DEFAULT_FIXTURES_DIR

LEDGER_PATH = Path(__file__).resolve().parent / "ledger.yaml"

_PROMPT = prompt_path("main_agent", "current")

_ANCHOR = re.compile(r"policy_id: ([a-z_.]+) -->(.*?)(?=<!--|$)", re.S)
"""Rule text runs from the anchor to the NEXT anchor, via lookahead.

The prompt carries several anchors on one line in its prose paragraphs, and a
greedy capture consumes the next one — an early draft of this module reported 50
rules where there are 58, and 23 guarded where there are 26. Both numbers were
wrong and both looked plausible.
"""


class _Folded(str):
    """Rendered as a YAML folded block scalar (`>-`) rather than quoted.

    Quoting would double every apostrophe, and these rules are full of them.
    """


yaml.add_representer(
    _Folded,
    lambda dumper, data: dumper.represent_scalar(
        "tag:yaml.org,2002:str", data, style=">"
    ),
)


def anchored_rules(prompt: Path | None = None) -> dict[str, str]:
    """Every `policy_id` anchored in the prompt, mapped to the rule's own words."""
    text = (prompt or _PROMPT).read_text()
    out: dict[str, str] = {}
    for match in _ANCHOR.finditer(text):
        body = re.sub(r"\s+", " ", match.group(2)).replace("**", "").strip()
        out[match.group(1)] = body.rstrip(" .,—-")
    return out


def guards(fixtures_dir: Path | None = None) -> dict[str, dict[str, str]]:
    """Rule id → {probe name: `<surface>/<file>` that holds it}.

    BOTH merge-gate surfaces, not just `turn_decisions`. They gate the same
    prompt, so a ledger reading one of them reports a rule as unguarded when the
    other holds it — and reports no change when that other surface's last
    fixture is deleted, which is the exact blind spot this module exists to
    close, merely relocated.

    The file column carries the surface because a bare file name stopped being
    unique once two directories fed this.
    """
    out: dict[str, dict[str, str]] = {}
    sources = (
        [(fixtures_dir, "")]
        if fixtures_dir
        else [
            (_DEFAULT_FIXTURES_DIR, "turn_decisions/"),
            (_STEP_SEQUENCE_FIXTURES, "run_effects/"),
        ]
    )
    for base, prefix in sources:
        for path in sorted(base.glob("*.yaml")):
            for probe in yaml.safe_load(path.read_text()) or []:
                for rule_id in probe.get("policy_ids") or []:
                    out.setdefault(rule_id, {})[probe["name"]] = prefix + path.name
    return out


def render(prompt: Path | None = None, fixtures_dir: Path | None = None) -> str:
    """The ledger file's exact contents, header included.

    Carries no timestamp on purpose: a generated date would make the committed
    file differ from a fresh render on every run, and the diff that is the whole
    point would become noise to be ignored.
    """
    rules = anchored_rules(prompt)
    held = guards(fixtures_dir)
    guarded = sum(1 for rule_id in rules if held.get(rule_id))

    header = f"""\
# Probe ledger for `main_agent` — which of its rules each probe guards.
#
# ONE LEDGER PER PROMPT, never one per surface: a rule guarded on one surface
# would read `probes: {{}}` in the other's ledger, and a fixture moving between
# surfaces would become two diffs instead of one line.
#
# {len(rules)} rules anchored in main_agent/{_PROMPT.name} · {guarded} guarded \
· {len(rules) - guarded} not.
#
# Spans BOTH merge-gate surfaces — `turn_decisions/` (one generation) and
# `run_effects/` (assertions across several of the agent's own steps). The file
# column names which.
# A rule with `probes: {{}}` has no probe — a line you can read, not a number to
# compute.
#
# GENERATED by `eval.merge_gates.ledger`, committed, and diffed by
# tests/eval/test_probe_ledger.py. Do not hand-edit: run `uv run poe ledger`.
# A diff means the corpus changed, and approving it is where that gets noticed.
#
# Thin on purpose. What a probe catches, why a case is phrased oddly, which
# absence it turns on — all of that lives in the fixture's `description`. The
# file name below is the pointer; searching the probe name is the lookup.

"""
    blocks: list[str] = []
    for rule_id in sorted(rules):
        entry: dict[str, Any] = {
            "rule": _Folded(rules[rule_id]),
            "probes": held.get(rule_id, {}),
        }
        blocks.append(
            yaml.dump(
                {rule_id: entry},
                sort_keys=False,
                width=86,
                allow_unicode=True,
                default_flow_style=False,
            )
        )
    return header + "\n".join(blocks)
