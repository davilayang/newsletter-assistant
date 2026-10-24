# Captured narratives

One file per article, each a real `narrative_v3` row from knowledge-pipeline's
`queue.db`, rendered through production's own renderer
(`_render_sections`, `knowledge/fetcher/kp_queue.py`). Frontmatter carries the
`content_id` the loader stamps into the turn, plus the row it came from.

A probe references one instead of inlining it:

```yaml
- role: tool
  tool_call_name: fetch_user_content
  narrative: agent-harness-nisi
```

The loader composes the turn through `core.extraction_format.format_tool_result`
— the same writer production uses — so a fixture cannot feed the model a shape
production never emits. It also rejects a reference that does not resolve, and a
pinned `expected_tool_arguments.content_id` that names an article the probe did
not script.

**These are captured, not authored. Do not edit them.** A probe needing
different content captures a different row; editing a file here silently changes
every probe that references it, and the file no longer matches the row its
frontmatter claims.

**`architect-interview` is reserved for judge criteria.** Examples in a judge
question's `criteria` are written on it rather than on the piece the probe
fetched, so a judge cannot pass or fail a reply by matching it to an example. No
probe may fetch it; `tests/eval/test_turn_decisions_narrative_ref.py` fails if one
does.
