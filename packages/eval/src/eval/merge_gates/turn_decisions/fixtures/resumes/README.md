# Captured resumes

One file per captured `resume_last_piece` result: everything said about a piece
in an earlier session, as production hands it to the agent when the user picks
the piece up again. Frontmatter records the row it came from.

A probe references one instead of inlining it:

```yaml
- role: tool
  tool_call_name: resume_last_piece
  resume: olickel-everything-ill-forget-about-evals
```

The loader substitutes the file body verbatim, and rejects a reference that does
not resolve: an unresolved one would leave the probe running with no resume and
reporting green.

**These are captured, not authored. Do not edit them.** A probe needing a
different earlier session captures a different row.
