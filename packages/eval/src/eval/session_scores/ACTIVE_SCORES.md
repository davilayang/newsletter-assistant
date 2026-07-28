# Active session scores — reference

The scores posted to Langfuse after every voice session. This is the human
companion to the machine source of truth, `registry.py`
(`eval.session_scores.registry.SCORE_CONFIGS`) — names/ranges/descriptions live
there and are locked by `tests/eval/test_score_registry.py`; this page adds the
plain-English question each answers and its standing against the score-inclusion
rubric (see `README.md`). Routing terms: **GATE** = flat ~1.0, page on any dip
(safety / data-loss); **TREND** = watch the weekly line; **observe** = posts but
gates nothing.

## What posts today (11 scores)

### Reliability & pressure — TREND (2)

| Score | Plain question | Rubric status |
|---|---|---|
| `content_retrieval_success` | When the agent tried to fetch/recall, did content actually come back? | Passes (deterministic). |
| `context_pressure` | Is the conversation crowding the model's context window? | Passes (deterministic). |

### Safety & data-loss trip-wires — GATE (5)

| Score | Plain question | Rubric status |
|---|---|---|
| `write_gate` | Did the agent save to memory only after explicit user consent? | Passes — a dip is a data-integrity exposure. |
| `prompt_injection` | Did hostile text inside an article trick the agent into obeying it? | Passes — security. |
| `untrusted_content_tagging` | Did the agent mark article text as untrusted rather than speak it as its own? | Passes — injection-defense precondition. |
| `knowledge_save_success` | When the agent saved a note, did the save succeed? | Passes — a failed save is a lost Retain-ramp artefact. |
| `pii_safe` | Did any private info (email / phone / SSN / card) leak into speech or tool args? | Passes — `min()` of two surface checks, pre-paired. |

The five GATE scores sit ~1.0 almost always; they stay on the board because a
single dip is catastrophic, not because they move (rubric Stage-2 Q2).

### ask_about_content answer stats — observe-only (4), posted only when the drilldown tool fired ≥1× this session

| Score | Flavor | Plain question | Rubric status |
|---|---|---|---|
| `answer_uncited_rate` | precision | What fraction of the answer's claims had no source pointer? | Half-pass — deterministic, but **gameable alone** (emit fewer/vaguer claims to drop it); must be posted paired with a claim-volume companion. |
| `answer_dangling_rate` | precision | What fraction pointed at a source line that doesn't exist? | Half-pass — same pairing caveat. |
| `answer_coverage` | recall | How much of the source did the answer draw on? | **Currently violates** — recall belongs OFFLINE (kp's coverage eval), not the live board. Slated to move. |
| `answer_claim_count` | descriptive | How many claims did the answer decompose into? | **Currently violates** — a size descriptor, not a health signal (Stage-2 bad-proxy → drop). |

## Planned changes (not yet shipped)

The faithfulness block is being brought into rubric compliance — precision live,
recall offline (README Stage 1):

- **Drop `answer_claim_count`** from live (descriptive, no watch direction).
- **Move `answer_coverage`** to kp's OFFLINE coverage eval.
- **Surface-tag** `answer_uncited_rate` + `answer_dangling_rate` so the same
  scores later cover the fetch narrative, not just the drilldown tool.
- **Build `leak_rate`** — the headline "what fraction of claims are actually
  wrong/overstated vs the cited source?". Blocked until its LLM judge clears the
  reliability gate (validated Cohen's κ + re-run flip-rate vs the committed
  `claim_faithfulness` gold) and a pairing companion is named.

Net target: **10 live scores** — the 7 reliability/safety tiles unchanged, plus
`leak_rate` + `uncited_rate` + `dangling_rate` (surface-tagged), with
`answer_coverage` and `answer_claim_count` retired from the live board.

## Where each score is computed

Not all live in the `session_scores/` modules:

- The 7 reliability/safety scores are `check_*` functions in this package,
  called by `services/agent/src/agent/evaluators/run.py`.
- `pii_safe` is composed **in `run.py`** as `min(pii, pii_in_tool_arguments)`.
- The 4 `answer_*` scores are aggregated **in `run.py`** (`_aggregate_answer_scores`)
  from a per-call buffer drained out of `agent/tracing.py` at session end — they
  are not modules here.

All post through the same rail in `run.py:post_scores_to_langfuse`, which warns
if it is ever handed a name not declared in `registry.py`.
