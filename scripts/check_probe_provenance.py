#!/usr/bin/env python3
"""Probe-fidelity checker — is a turn_decisions case's declared provenance true?

Each probe may declare a ``provenance:`` block tagging its base case and each
variation with a fidelity level against recorded production:

    4 verbatim      every scripted turn matches the cited prod session, in order,
                    tool results byte for byte
    3 trimmed       user turns match; context is an in-order subset of the session
    2 transplanted  user turns match a prod turn; context comes from elsewhere
    1 paraphrased   cites a prod turn but the text differs (difflib ratio reported)
    0 synthetic     no prod source; the probe description must say "synthetic"

The script recomputes each level from prod ``sessions.events`` (read-only, via
the Datasette JSON API over Tailscale) and exits 1 when a declared level is
false, or when a probe described as a "production failure" / "recorded" has a
base case below level 3. Prod is never mocked: an unreachable Datasette exits 2.

Needs the Tailnet, so it is not run in CI.

Usage:
    uv run python scripts/check_probe_provenance.py <fixture.yaml>
    uv run python scripts/check_probe_provenance.py <fixture.yaml> \\
        --declare-base L2 [--probe NAME]     # fixture carries no provenance yet
"""

import argparse
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

from collections import Counter
from collections.abc import Callable
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

import yaml

from eval.merge_gates.turn_decisions.loader import PROVENANCE_TAG, Probe, load_probes

DATASETTE = "https://ubuntu-16gb-hel1-1.tailb6592a.ts.net/databases/sessions.json"

Events = list[dict[str, Any]]
ToolCalls = dict[int, dict[str, Any]]
Fetch = Callable[[str], tuple[Events, ToolCalls]]


def query(sql: str, **params: str) -> list[dict[str, Any]]:
    qs = urllib.parse.urlencode({"sql": sql, "_shape": "array", **params})
    try:
        with urllib.request.urlopen(f"{DATASETTE}?{qs}", timeout=30) as r:
            data = json.load(r)
    except (urllib.error.URLError, TimeoutError) as exc:
        print(
            f"Datasette unreachable ({exc}) — is Tailscale up? Not mocking prod.",
            file=sys.stderr,
        )
        sys.exit(2)
    if isinstance(data, dict):  # Datasette's error payload: {"ok": false, "error": ...}
        print(f"Datasette error: {data.get('error', data)}", file=sys.stderr)
        sys.exit(2)
    return data


def fetch_session(session: str) -> tuple[Events, ToolCalls]:
    events = query(
        "select seq, type, content, tool_call_ref from events "
        "where session_id = :s order by seq",
        s=session,
    )
    ids = sorted({e["tool_call_ref"] for e in events if e["tool_call_ref"]})
    calls = (
        query(
            "select id, tool_name, arguments, result from tool_calls "
            f"where id in ({','.join(map(str, ids))})"
        )
        if ids
        else []
    )
    return events, {c["id"]: c for c in calls}


def _prod_keys(events: Events, calls: ToolCalls, before_seq: int) -> list[tuple]:
    keys: list[tuple] = []
    for e in events:
        if e["seq"] >= before_seq:
            break
        kind, ref = e["type"], e["tool_call_ref"]
        if kind == "user_msg":
            keys.append(("user", e["content"]))
        elif kind == "assistant_msg":
            keys.append(("assistant", e["content"]))
        elif kind == "tool_call":
            keys.append(("call", calls[ref]["tool_name"], calls[ref]["arguments"]))
        elif kind == "tool_result":
            keys.append(("result", calls[ref]["result"]))
    return keys


def _script_keys(turns: list[Any]) -> list[tuple]:
    keys: list[tuple] = []
    for t in turns:
        if t.role == "tool":
            keys.append(("result", t.content))
            continue
        if t.role == "assistant":
            if t.content is not None:
                keys.append(("assistant", t.content))
            keys += [("call", c.name, c.arguments) for c in t.tool_calls]
        else:
            keys.append(("user", t.content))
    return keys


def compute_level(
    turns: list[Any], events: Events, calls: ToolCalls, seqs: list[int]
) -> tuple[int, str]:
    """Level of a case against one prod session; ``seqs`` are the prod user turns
    the case's trailing user turns claim to be. A case ending on a tool result or
    an assistant turn cites one seq instead: either the event the agent produces
    next, so every scripted turn is context compared against prod before it, or
    the prod user line its last user turn copies, which scores at most L2."""
    if turns and turns[-1].role != "user":
        agent = {e["seq"] for e in events if e["type"] in ("assistant_msg", "tool_call")}
        prod_user = {e["seq"]: e["content"] for e in events if e["type"] == "user_msg"}
        if len(seqs) == 1 and seqs[0] in prod_user:
            # Cites only the user line: the chain after it is scripted, so at best
            # a real line moved into another context.
            last = next(t for t in reversed(turns) if t.role == "user")
            if last.content != prod_user[seqs[0]]:
                return 1, "user line differs from prod"
            return 2, "user line verbatim, tool chain scripted"
        if len(seqs) != 1 or seqs[0] not in agent:
            return 1, "a case not ending on a user turn cites one agent event"
        return _context_level(_script_keys(turns), _prod_keys(events, calls, seqs[0]))
    n = len(seqs)
    tail_start = len(turns)
    while tail_start > 0 and turns[tail_start - 1].role == "user":
        tail_start -= 1
    if len(turns) - tail_start < n:
        return 1, "fewer trailing user turns than cited"
    tail, context = turns[len(turns) - n :], turns[: len(turns) - n]
    prod_user = {e["seq"]: e["content"] for e in events if e["type"] == "user_msg"}
    ratios = [
        SequenceMatcher(None, t.content, prod_user.get(s) or "").ratio()
        for t, s in zip(tail, seqs)
    ]
    if any(t.content != prod_user.get(s) for t, s in zip(tail, seqs)):
        return 1, f"ratio {min(ratios):.2f}"
    return _context_level(_script_keys(context), _prod_keys(events, calls, min(seqs)))


def _context_level(ours: list[tuple], prefix: list[tuple]) -> tuple[int, str]:
    if ours == prefix:
        return 4, "verbatim"
    rest = iter(prefix)
    if all(k in rest for k in ours):  # in-order subset
        return 3, "trimmed"
    return 2, "transplanted"


def parse_tag(tag: str) -> tuple[int, str | None, list[int]]:
    m = PROVENANCE_TAG.match(tag)
    if not m:
        sys.exit(f"bad provenance tag {tag!r}")
    seqs = [int(s) for s in m.group(2).split(",")] if m.group(2) else []
    return int(tag[1]), m.group(1), seqs


def case_level(turns: list[Any], tag: str, fetch: Fetch) -> tuple[int, str]:
    _, session, seqs = parse_tag(tag)
    if session is None:
        return 0, "synthetic"
    events, calls = fetch(session)
    return compute_level(turns, events, calls, seqs)


def locate_tag(turns: list[Any], declared: str) -> str:
    """Resolve a bare ``--declare-base L<n>`` to a tag by finding prod sessions
    whose user turn equals the case's last user turn, keeping the best level.
    A case ending on a tool or assistant turn has no user turn to search by, so it
    is refused rather than reported as synthetic."""
    tail = turns[-1]
    if tail.role != "user":
        raise SystemExit("--declare-base needs a case ending on a user turn")
    n = 1
    while n < len(turns) and turns[-n - 1].role == "user":
        n += 1
    hits = query(
        "select session_id, seq from events where type = 'user_msg' and content = :c",
        c=tail.content,
    )
    best, best_tag = -1, "L0 synthetic"
    for h in hits:
        seqs = list(range(h["seq"] - n + 1, h["seq"] + 1))
        tag = f"L1 prod:{h['session_id']}:{','.join(map(str, seqs))}"
        lvl = case_level(turns, tag, fetch_session)[0]
        if lvl > best:
            best, best_tag = (
                lvl,
                f"L{lvl} prod:{h['session_id']}:{','.join(map(str, seqs))}",
            )
    return best_tag


def check_probe(
    probe: Probe, cases: list[Probe], fetch: Fetch, declare_base: str | None = None
) -> tuple[str, list[str]]:
    """Return (per-case level line, breaches) for one probe and its expanded cases."""
    prov = probe.provenance
    if prov is None and declare_base is None:
        return f"{probe.name}: no provenance declared (skipped)", []
    declared_levels: list[int]
    if prov is not None:
        tags = [prov.base, *prov.variations]
        declared_levels = [int(t[1]) for t in tags]
    else:
        assert declare_base is not None
        located = (
            declare_base
            if " " in declare_base
            else locate_tag(cases[0].turns, declare_base)
        )
        tags, declared_levels, cases = [located], [int(declare_base[1])], cases[:1]
    desc = (probe.description or "").lower()
    levels, breaches = [], []
    for case, tag, declared in zip(cases, tags, declared_levels):
        computed, detail = case_level(case.turns, tag, fetch)
        levels.append(computed)
        if computed != declared:
            breaches.append(
                f"{case.name}: declared L{declared}, computed L{computed} ({detail})"
            )
        if computed == 0 and "synthetic" not in desc:
            breaches.append(
                f"{case.name}: L0 but the description never says 'synthetic'"
            )
    if ("production failure" in desc or "recorded" in desc) and levels[0] < 3:
        breaches.append(
            f"{probe.name}: described as a recorded production failure but base is L{levels[0]}"
        )
    dist = " ".join(f"L{k}x{v}" for k, v in sorted(Counter(levels).items()))
    return f"{probe.name}: {dist}", breaches


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[0])
    ap.add_argument("fixture", type=Path)
    ap.add_argument(
        "--declare-base", help="tag or bare level for probes with no provenance"
    )
    ap.add_argument("--probe", help="only probes whose name contains this")
    args = ap.parse_args()

    names = [e["name"] for e in yaml.safe_load(args.fixture.read_text())]
    expanded = load_probes(args.fixture.parent)
    all_breaches: list[str] = []
    for name in names:
        if args.probe and args.probe not in name:
            continue
        cases = [
            p for p in expanded if p.name == name or p.name.startswith(f"{name}::")
        ]
        line, breaches = check_probe(cases[0], cases, fetch_session, args.declare_base)
        print(line)
        all_breaches += breaches
    for b in all_breaches:
        print(f"BREACH {b}")
    return 1 if all_breaches else 0


if __name__ == "__main__":
    sys.exit(main())
