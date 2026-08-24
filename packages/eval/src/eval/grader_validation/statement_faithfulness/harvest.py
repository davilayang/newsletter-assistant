import json

from pathlib import Path

from core.grounding import build_citable_units

from eval.grader_validation.statement_faithfulness.schema import HarvestedStatement
from eval.merge_gates.answer_faithfulness import FIXTURES as AQ_FIXTURES
from eval.merge_gates.answer_faithfulness import load_cases, load_gold

# The answer arms whose emitted statements harvest() explodes (reads
# answer_faithfulness/fixtures/arm_outputs_<arm>.jsonl). The gold's constructed
# half (source_arm="constructed") is Opus-authored and added directly to the
# statement fixtures — it bypasses harvest() and is intentionally absent here.
# ponytail: STALE re-run tooling. answer_faithfulness collapsed to a single
# shipped subject (its per-arm dumps became one runs/outputs.jsonl, no D arm), so
# harvest() now finds nothing and returns []. The committed screen gold is frozen
# and does NOT need re-harvest — this only matters if you ever re-harvest, which
# would need updating this path to runs/outputs.jsonl + rethinking the D-arm
# fabrication region.
ARMS = ("C", "claims_first", "D")


def stratum_tags(cited_indices: list[int], n_units: int, polarity: str) -> list[str]:
    tags: list[str] = []
    if not cited_indices:
        tags.append("uncited")
    elif any(i < 0 or i >= n_units for i in cited_indices):
        tags.append("dangling")
    if polarity == "negative":
        tags.append("neg_polarity")
    return tags


def explode(
    row: dict, content_id: str, units: list[str], polarity: str
) -> list[HarvestedStatement]:
    out: list[HarvestedStatement] = []
    for c in row.get("statements", []):
        ci = c.get("cited_indices", [])
        out.append(
            HarvestedStatement(
                content_id=content_id,
                iid=row["iid"],
                statement_text=c["text"],
                cited_indices=ci,
                source_arm=row["arm"],
                stratum_tags=stratum_tags(ci, len(units), polarity),
            )
        )
    return out


def harvest(fixtures_dir: Path | None = None) -> list[HarvestedStatement]:
    fixtures_dir = Path(fixtures_dir) if fixtures_dir else AQ_FIXTURES
    cases = load_cases()
    gold = {g.iid: g for g in load_gold()}
    out: list[HarvestedStatement] = []
    for arm in ARMS:
        p = fixtures_dir / f"arm_outputs_{arm}.jsonl"
        if not p.exists():
            continue
        for line in p.read_text().splitlines():
            if not line.strip():
                continue
            row = json.loads(line)
            case = cases.get(row["iid"])
            units = build_citable_units(case.content_md) if case else []
            g = gold.get(row["iid"])
            polarity = (g.polarity if g else "") or ""
            content_id = case.content_id if case else ""
            out.extend(explode(row, content_id, units, polarity))
    return out
