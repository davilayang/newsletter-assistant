import json

from pathlib import Path

from agent.tools.grounding import build_citable_units

from eval.grader_validation.claim_faithfulness.schema import HarvestedClaim
from eval.merge_gates.answer_faithfulness import FIXTURES as AQ_FIXTURES
from eval.merge_gates.answer_faithfulness import load_cases, load_gold

# The answer arms whose emitted claims harvest() explodes (reads
# answer_faithfulness/fixtures/arm_outputs_<arm>.jsonl). The gold's constructed
# half (source_arm="constructed") is Opus-authored and added directly to the
# claim fixtures — it bypasses harvest() and is intentionally absent here.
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
) -> list[HarvestedClaim]:
    out: list[HarvestedClaim] = []
    for c in row.get("claims", []):
        ci = c.get("cited_indices", [])
        out.append(
            HarvestedClaim(
                content_id=content_id,
                iid=row["iid"],
                claim_text=c["text"],
                cited_indices=ci,
                source_arm=row["arm"],
                stratum_tags=stratum_tags(ci, len(units), polarity),
            )
        )
    return out


def harvest(fixtures_dir: Path | None = None) -> list[HarvestedClaim]:
    fixtures_dir = Path(fixtures_dir) if fixtures_dir else AQ_FIXTURES
    cases = load_cases()
    gold = {g.iid: g for g in load_gold()}
    out: list[HarvestedClaim] = []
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
