# Verification — decisions, aggregated

**A readable view *into* verification, not a ledger.** The source of truth is the
**Knowledge OS — Decisions** Notion database; this doc groups the
verification-relevant rows by the **design question** each answers, tells the arc
of how that part got its shape, and links every underlying row back to Notion. Read
the themes for the story; use the reference index at the bottom for status +
traceability.

## How this table is maintained

The Notion **Knowledge OS — Decisions** DB is the source of truth (data-source
`36ed130d-6131-8005-93ac-000bc36ee250`; filter to Scope ∈ {`newsletter-assistant`,
`eval`, `extraction`} and a title mentioning grounding / verify / answer / claim /
citation / judge / card). When a decision changes, **update the Notion row first**,
then re-aggregate here. Status vocabulary (from the DB): **Active** (in force),
**Pending** (agreed, not yet enforced), **Reversed**, **Superseded**.

## Decision lineage

The load-bearing arcs — the reversals and retirements are the story, not noise.

```
ANSWER ARCHITECTURE
  3-call recall-max pipeline ──reversed: eval showed 5–7× more fabrication──► constrained single call ✓ live

CITATION CONTRACT
  verbatim-quote match ──lost bake-off: fabrication-prone, fails on transcripts──► index-pointer [i] ✓ live

IN-TOOL VERIFIER (the hot-path gate)
  lexical gate, shipped 0.46.2 ──iterated 0.46.2–0.46.5──► retired 0.46.10 ──► observe-only
      (over-refused: spoke on only ~27% of real answers)                            │
                                                                                    ▼
                                                        semantic check moved OFF the hot path
                                                                                    │
                                                                                    ▼
                                          post-session LLM judge (claude-sonnet-5) ✓ calibrated
                                          (binary κ 0.716 / leak-recall 0.94)

FRONT-DOOR CARDS
  per-turn system-message injection ──ablation: authority-inversion suppressed retrieval──► dropped (default off)
```

## The themes

### 1. Answer architecture — *what shape is the answer?*

The first guardrail was a prompt rubric ([shape rubric + anti-hallucination
clause](https://app.notion.com/36fd130d61318170811cdf02fb0c2cb5), 2026-05-29). The
answer then went structured — and an eval **reversed** the ambitious bet: the 3-call
recall-max pipeline fabricated 5–7× more, so it was cut to a **constrained single
call** ([answer-architecture reversal](https://app.notion.com/3a3d130d6131819289bcd594b1a76bd6),
2026-07-20). The load-bearing mechanism is the **claims-first shape** — claims
committed to source indices *before* the spoken prose, so the prose is a projection
of already-cited claims ([claims-first over answer-first](https://app.notion.com/3a4d130d61318167932fe7617b002715),
2026-07-21). *Live model is `gpt-4.1-mini`; the eval recommended a `gpt-5`-family
upgrade — a separate, not-yet-shipped follow-up.*

### 2. Citation contract — *what do claims point at?*

Claims cite **numbered source units by index**, chosen over brittle verbatim-quote
matching (fabrication-prone, and it fails on near-punctuation-free transcripts)
([cite-by-index + verify](https://app.notion.com/39cd130d6131812f80d7d45101875f33),
2026-07-13). The numbering function is a single-writer shared by production and the
offline eval runners, so prod and eval score against identical indices — no drift.

### 3. The judge — *who checks truth, and is it trusted?*

The semantic check is **one entail primitive**, not a 4-stage chain (decompose is
free — claims are already atomic; align is settled — entail against raw source;
aggregate is trivial). The judge is **`claude-sonnet-5`, cross-family** to the
`gpt-4.1-mini` agent (avoids same-family self-preference; Ollama/Groq/Haiku ruled
out on evidence). **Calibration cleared** against the 100-claim human gold: binary
κ 0.716, leak-recall 0.94 (15/16 fabrications caught, zero waved through). All three
land in one Notion decision ([post-session judge + 3 trust
scores](https://app.notion.com/3b1d130d613181debd8df08271cca553), 2026-07-30).
*Also theme 4 (it ships post-session, not as a live gate) and theme 5 (the scores).*

### 4. Action policy — *what happens when a failure is caught?*

The in-tool **lexical gate was built and shipped** (0.46.2), then **retired**
(0.46.10) — it over-refused, speaking on only ~27% of real answers — collapsing the
tool to **observe-only** ([drop the in-hot-path gate](https://app.notion.com/3a3d130d6131818494e4e65d82f2b858),
2026-07-20). The semantic check moved off the hot path to the post-session judge
(theme 3). Standing rule for any future gate: it **splits by direction** — a hard
floor blocks clear fabrication (safety), softer degradations are reported not
blocked ([release gate split](https://app.notion.com/39cd130d613181e79848cce29075356c),
2026-07-13), so one strict gate on a noisy judge can't suppress good answers.
*Downstream cleanup (execution pending, not a Notion row): the retired lexical
verifier's eval package is slated for deletion — its mechanism was decided against.*

### 5. What we measure — *which signals ship?*

An **inclusion rubric** decides which signals earn a live Langfuse tile vs go
offline ([4-way score rubric](https://app.notion.com/3a3d130d6131818f9672e7aa17f51b57),
2026-07-20), refined to **precision-first**. The shipped set (part of the 2026-07-30
judge decision): **`answer_fabrication_free`** (headline, suppressed below 0.8
judged-coverage), **`answer_judged_coverage`** (the guardrail — makes a partial
judge outage visible so it can't inflate the headline), **`answer_structural_integrity`**
(deterministic, works pre-calibration). The overstatement / leap signal is
**deferred** — E10 showed it noisier than the fabrication score. *(Scores originate
in the theme-3 judge row.)*

### 6. Front-door guardrails — *does prepared context corrupt grounding?*

Prepared cards must **route into verified retrieval, not be spoken as the answer**
([Topic Card = lead, not answer bank](https://app.notion.com/3a1d130d613181738487e3575f507dda),
2026-07-18). A card-ablation eval then found a system-role card structurally
out-ranks the tool-role source and **suppresses** verified retrieval (authority
inversion) → **drop the per-turn Topic Card injection**
([drop Topic Card injection](https://app.notion.com/3a2d130d61318108ba7cea6bd821cacb),
2026-07-19), and the same reasoning generalised to the **Profile Card**
([drop Profile Card injection](https://app.notion.com/3a6d130d6131819eb3a4dd74c12bb4b5),
2026-07-23). Both default off — protecting the grounded path.

### 7. Scope & substrate — *how far, and on what?* (mostly open)

Verification is scoped to the drill-down today; the open moves:

- **Extend to the summary narrative** — the unguarded, most-heard surface. Favoured:
  per-thread `cited_indices` on the threads-first summary (a *lightweight*
  grounding-by-construction), over a claims-twin (verifies the wrong thing) or a full
  claims-structure mirror of the drill-down (heaviest — gates first-audio). A
  fidelity grader already exists ([faithful / distorted / absent narrative
  grading](https://app.notion.com/3a6d130d613181d89b9ef1a92653ec2d), 2026-07-23).
  Hard dependency: a shared cross-repo citable-unit chunker. *(Pending.)*
- **Typed-claim provenance** — source / user / derived classes + a lineage edge
  ([ADR-018](https://app.notion.com/396d130d613181e79c84d7cb9c578954), 2026-07-07):
  the substrate for capturing the user's *own* claims, not just the source's.
- **KP as single-writer of a shared source-claim _decomposition_** — open, and
  distinct from the already-rejected "KP claims as verification _target_" (that
  over-refused, inheriting KP's extraction misses). Hard-gated on KP extraction
  quality being *proven* first; a future architecture move, not an immediate
  dependency. *(Pending.)*
- **Retrieval vs verify-all** — retrieval is *not* a live arm (0 of 107 real
  questions asked for a specific value; the gold can't decide it). If ever built,
  a long-content pre-pruner, not a replacement. *(Pending.)*

## Reference index — every verification-relevant row (traceability)

Source-of-truth rows, newest first. Status + `Decided` date mirror the Notion DB.

| Decided | Decision (→ Notion) | Status | Theme |
|---|---|---|---|
| 2026-07-30 | [Post-session judge + 3 trust scores](https://app.notion.com/3b1d130d613181debd8df08271cca553) | Active | 3, 4, 5 |
| 2026-07-23 | [Drop per-turn Profile Card injection](https://app.notion.com/3a6d130d6131819eb3a4dd74c12bb4b5) | Active | 6 |
| 2026-07-23 | [Narrative-fidelity grading (faithful/distorted/absent)](https://app.notion.com/3a6d130d613181d89b9ef1a92653ec2d) | Active | 7 |
| 2026-07-21 | [Ship claims-first answer shape](https://app.notion.com/3a4d130d61318167932fe7617b002715) | Active | 1 |
| 2026-07-20 | [Answer-architecture reversal → constrained single call](https://app.notion.com/3a3d130d6131819289bcd594b1a76bd6) | Reversed | 1 |
| 2026-07-20 | [Drop the in-hot-path grounding gate → observe-only](https://app.notion.com/3a3d130d6131818494e4e65d82f2b858) | Active | 4 |
| 2026-07-20 | [Simplify Langfuse scores (4-way inclusion rubric)](https://app.notion.com/3a3d130d6131818f9672e7aa17f51b57) | Active | 5 |
| 2026-07-19 | [Drop per-turn Topic Card injection](https://app.notion.com/3a2d130d61318108ba7cea6bd821cacb) | Active | 6 |
| 2026-07-18 | [Topic Card is a lead, not an answer bank](https://app.notion.com/3a1d130d613181738487e3575f507dda) | Active | 6 |
| 2026-07-13 | [Extraction grounding: cite-by-index + verify](https://app.notion.com/39cd130d6131812f80d7d45101875f33) | Active | 2 |
| 2026-07-13 | [Verifier release gate split — safety hard, quality report](https://app.notion.com/39cd130d613181e79848cce29075356c) | Active | 4 |
| 2026-07-07 | [Typed-claim provenance (ADR-018)](https://app.notion.com/396d130d613181e79c84d7cb9c578954) | Active | 7 |
| 2026-05-29 | [ask_about_content shape rubric + anti-hallucination clause](https://app.notion.com/36fd130d61318170811cdf02fb0c2cb5) | Active | 1 |

*The retired lexical-verifier eval-package deletion (theme 4 tail) is tracked in
code, not a Notion decision row, so it has no link here.*
