"""Smoke test for PR #272 — verify sub_agent_call labels telemetry with the
actual backend that answered, not the FallbackAdapter class name.

Fetches a real arxiv paper, then runs sub_agent_call against the full v3
extraction prompt N times. Reports per-run model, is_fallback, and latency.

Usage:
  uv run python scripts/smoke_test_sub_agent.py [arxiv_url] [n_runs]
  uv run python scripts/smoke_test_sub_agent.py https://arxiv.org/abs/2510.26854 3
"""

import asyncio
import os
import sys
import uuid

os.environ.setdefault("OTEL_LOG_LEVEL", "WARNING")

_DEFAULT_URL = "https://arxiv.org/abs/2510.26854"


async def main() -> int:
    url = sys.argv[1] if len(sys.argv) > 1 else _DEFAULT_URL
    n_runs = int(sys.argv[2]) if len(sys.argv) > 2 else 3

    # Initialise tracing before importing sub_agent (production lazy-imports it
    # inside extract_content; this mirrors that order).
    from agent import tracing
    from knowledge import session_store

    session_id = f"smoke-{uuid.uuid4().hex[:12]}"
    print(f"\n=== Smoke test session_id: {session_id} ===")
    print(f"=== URL: {url} ===")
    print(f"=== Runs: {n_runs} ===\n")

    session_store.create_session(session_id)
    tracing.init()
    tracing.set_session_id(session_id, initial_turn_count=0)

    from agent.sub_agent import sub_agent_call
    from core.prompts import get_prompt
    from knowledge.fetcher.service_client import _fetch_via_service_sync

    print("Fetching arxiv content via fetcher service...")
    fetch_start = asyncio.get_event_loop().time()
    fetch_result = _fetch_via_service_sync(url=url, kind="arxiv")
    fetch_dur = (asyncio.get_event_loop().time() - fetch_start) * 1000
    if not fetch_result.content:
        print("FAILED: arxiv fetch via service returned empty content")
        return 1
    content = fetch_result.content
    print(f"  fetched {len(content):,} chars in {fetch_dur:.0f}ms\n")

    instruction = get_prompt("extraction", "v3")

    rows: list[dict[str, object]] = []
    for i in range(1, n_runs + 1):
        print(f"--- Run {i}/{n_runs} ---")
        try:
            result = await sub_agent_call(
                content=content,
                instruction=instruction,
                caller_name=f"smoke_test_arxiv_{i}",
                session_id=session_id,
                max_completion_tokens=1500,
            )
            print(
                f"  model={result.model:42}  in={result.input_tokens or '?':>5}  "
                f"out={result.output_tokens or '?':>4}  ms={result.duration_ms:>6.0f}"
            )
            rows.append(
                {
                    "run": i,
                    "model": result.model,
                    "input_tokens": result.input_tokens,
                    "output_tokens": result.output_tokens,
                    "duration_ms": round(result.duration_ms),
                }
            )
        except Exception as exc:
            print(f"  FAILED: {type(exc).__name__}: {exc}")
            for note in getattr(exc, "__notes__", []):
                print(f"  note: {note}")
            rows.append(
                {
                    "run": i,
                    "error": f"{type(exc).__name__}: {exc}",
                }
            )
        print()

    # Summary
    print("--- Summary ---")
    print(f"{'Run':>3}  {'Model':42}  {'is_fb':5}  {'ms':>6}")
    for row in rows:
        if "error" in row:
            print(f"{row['run']:>3}  ERROR: {row['error']}")
            continue
        model = str(row["model"])
        is_fb = "True" if "FallbackAdapter" not in model and model.endswith(
            "gpt-4.1-mini"
        ) else "False"
        # Heuristic — actual is_fallback is in DB; print rough hint.
        print(f"{row['run']:>3}  {model:42}  {is_fb:5}  {row['duration_ms']:>6}")

    # Also print authoritative is_fallback from DB rows.
    print("\n--- Authoritative DB rows (sessions.db.llm_events) ---")
    events = session_store.get_llm_events(session_id)
    for ev in events:
        print(
            f"  model_label={ev.model_label:42}  is_fallback={ev.is_fallback}  "
            f"total_ms={ev.total_ms:>6.0f}  in={ev.input_tokens}  out={ev.output_tokens}"
        )

    tracing.force_flush()
    tracing.flush_pending()
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
