# `personalisation/` — a more encouraged learning experience

**Status:** placeholder. Active design happens in a separate work stream; this
file reserves the home and states the scope so the tree is complete.

## Scope

Personalisation here is **not** ad-targeting or preference tuning. It is about
making the agent turn passive consumption into an *encouraged learning
experience* — the agent shouldn't just deliver a summary the user nods along to
(that consolidates nothing), it should draw the user into producing their own
articulation of what they read (paraphrase, objection, transfer to their own
work) and adapt to what the user already knows.

This is the second of the two critical, iterating subsystems (the first is
[`../verification/`](../verification/)).

## Where the design lives right now

The substrate pieces that personalisation builds on exist in code; the main agent receives neither card:

- **Profile Card** — compact stable user memory (role, project, expertise,
  curiosity, preference).
- **Topic Card** — prepared content memory for the current fetched item.
- **Response Policy** — the per-turn control object that shapes how a turn is
  answered.

The forward design (the articulation loop, typed user-vs-source claims, capturing
the user's own productions as durable memory) is being worked in a separate
session. When that work settles, its design decisions land here — same convention
as verification: investigations stay in the gitignored `ai-findings/` /
`ai-plannings/`, and the durable design choices are written into this tracked
folder, self-contained.
