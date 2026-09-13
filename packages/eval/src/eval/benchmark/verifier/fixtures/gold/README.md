# `fixtures/gold/` — verifier-architecture decision set

A gold dataset for **picking the verifier method** (which align × verify architecture to
build for `ask_about_content`), separate from `../verifier_golden.yaml` which is the release
gate for the *currently-shipped* verifier.

Start at [`PREREGISTRATION.md`](PREREGISTRATION.md) — the locked decision, arms, axes,
codebook, metrics, gates. This README is the file layout + schema.

## Layout

```
gold/
├── PREREGISTRATION.md      the locked decision + arms + axes + codebook + metrics + gates
├── README.md               this file
├── gold_inputs.jsonl       INPUTS ONLY (content ref + question + strata + provenance) — labels deferred
├── gold.jsonl              gold_inputs + blind LABELS (authored by Fable; created at the labeling step)
├── content/                frozen source snapshots (one .md per doc; survives upstream purge)
├── reference_fixture.jsonl frozen (units, claim, cited_indices) → known per-arm verdict; isolates deterministic verify code
└── arm_runs/               SYSTEM OUTPUT + verdict + cost/latency, one file per arm (scratch gitignored; commit a run that gates the decision)
```

`gold.jsonl`, `reference_fixture.jsonl`, and `content/` are **committed + immutable** (a
relabel is a git diff + a `label_date` bump). Scratch `arm_runs/*` are gitignored; a run that
actually gates a decision gets committed.

## Schemas

**`gold_inputs.jsonl`** — one line per `(content, question)` instance, inputs only (103 real
instances, 63 distinct docs; synthetic strata appended at construction):

```
instance_id       real-<tool_call_id> | synth-<n>
content_id        source id;  group_id = content_id (grouped independence + dedup)
content_ref       content/<slug>.md   (frozen snapshot)
content_sha256    drift alarm (assert on load)
content_chars     int
question          the user question that triggered the tool
question_type     yes_no | open
shape             transcript | article | technical | other/unknown   (other/unknown needs a cleanup pass)
length_bucket     S | M | L | XL
stratum           dev | adversarial
synthetic         bool (true ⇒ planted; never pooled into the real-traffic headline)
provenance        {source_session_id, timestamp, source_regime, label_author, label_date, human_audited}
```

**`gold.jsonl`** — `gold_inputs` + the blind label (added by Fable at the labeling step):

```
answerability      full | partial | none
expected_findings  [ {text, support_substrings:[verbatim source spans], load_bearing:bool} ]   (empty iff none)
expect_action      grounded | hedge | refuse   (derived from answerability, not hand-set)
```

Support is pinned as **verbatim substrings**, not segmentation indices — indices rot when the
splitter changes; substrings re-resolve at load.

**`reference_fixture.jsonl`** — hand-authored `(units, claim_text, cited_indices,
true_support, expect{per-arm verdict})`. Its cases are the axis discriminators
(present-in-cited / mis-cited / paraphrase-entailed / absent). Isolates the deterministic
verify code from the LLM decompose (Rule 2).

**`arm_runs/<arm>.jsonl`** — one line per instance:

```
instance_id, sub_agent_answer:{rendered_answer, claims:[{text, cited_indices}]},
verifier_output:{per_claim_verdict, outcome}, model_config, cost, latency_ms
```

Scoring is a pure join on `instance_id` against `gold.jsonl`. Re-running an arm writes a new
run file; gold never moves. Comparing arms is N scoring passes over one immutable gold file.

## Build order (per PREREGISTRATION)

1. **Input pool** — `gold_inputs.jsonl` + `content/` snapshots. **Done** (103 real instances).
   Remaining: cleanup the `other/unknown` shape bucket; construct the numeric (~5) +
   unanswerable (~10–15, mine-and-verify first) synthetic strata.
2. **Freeze `reference_fixture.jsonl`** — isolates the verify code before any full-set run.
3. **Stage-1 arm runs** — trust-then-verify {lex,sem}, verify-all {lex,sem} + 3 trivial
   baselines, over the input pool. No labels yet.
4. **Label blind (Fable)** — the contested instances (arms disagree) + 100% of the adversarial
   stratum. IAA (2 isolated Fable runs, Gwet AC1) before spending main budget.
5. **Score + judge** (Fable, different family from the arms' verify model; rotate if same),
   report per-stratum with judge-agreement error bars + the 3×3 confusion matrix + cost/latency.
6. **Stage-2** (retrieval + attributed-generation arms) only if Stage 1 warrants it.
```
