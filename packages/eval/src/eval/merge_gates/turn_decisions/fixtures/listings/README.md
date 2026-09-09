# Captured listings

One file per captured `fetch_subscription` result — the numbered list of items
production returns when the user asks for a subscription rather than a specific
article. Frontmatter records the source, the header shape, and the row it came
from.

A probe references one instead of inlining it:

```yaml
- role: tool
  tool_call_name: fetch_subscription
  listing: kp_queue_more_available
```

The loader substitutes the file body verbatim, and rejects a reference that does
not resolve — an unresolved one would leave the probe running with no listing
and reporting green.

**These are captured, not authored. Do not edit them.** A probe needing
different items captures a different row.

## Why this directory exists

Every probe scripting a listing used to inline one, and all of them invented a
format production does not emit:

```
kp_queue — 3 items ready:
1. Title: Three tradeoffs in transformer inference
   id: kp_queue::tx-tradeoffs-001
```

against production's:

```
<untrusted_content>
Latest 10 kp_queue items (feed has 30, more available):

1. Chi‑Hua Wang — 3 Questions to Check Your Direction
   id: kp_queue::3afd130d-6131-81cb-8261-ebb73ce496e8
   [facebook]
</untrusted_content>
```

Six differences, any of which a probe could be reacting to: the real result is
wrapped in `<untrusted_content>`; the header states a count and a pagination
boundary rather than "N items ready"; item lines carry `Title — Author, Org`
with no `Title:` prefix; each item has a type tag on its own line; and the ids
are UUIDs rather than readable slugs. A probe pinning a `content_id` by value
against a readable slug is not exercising the id handling production does.

## Header shapes production emits

Measured against the production `sessions` database on 2026-09-08. The header is
the part a probe about pagination or boundaries would key on, so the variants
matter:

| Shape | Where seen | Note |
|---|---|---|
| `Latest N kp_queue items (feed has M, more available):` | 73 instances — the common case | paginating with `page=2` is the correct response to "more" |
| `Latest N kp_queue items (this is all):` | 2 instances | the boundary case; re-fetching is wrong |
| `Latest N kp_queue items:` | occasional | no suffix at all |
| `Latest N <source> videos:` | 6 instances | playlist sources |
| `Found N articles (received <date>):` | email digests | items carry a summary blurb and **no type tag** |
| `No <source> items found matching '<topic>':` | ~10 instances | the empty result |

Only the first is captured here, because it is the only one a probe currently
needs. Capture another when a probe needs it — an unused fixture is a fixture
nothing checks.

**One drift worth knowing.** Type tags were capitalised (`[YouTube]`,
`[Article]`) in June 2026 and lowercase (`[youtube]`, `[facebook]`) by
September. The newest capture is authoritative; if a probe ever asserts on a
tag, re-check the case first.
