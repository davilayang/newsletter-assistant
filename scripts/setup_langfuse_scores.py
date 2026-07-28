#!/usr/bin/env python3
# scripts/setup_langfuse_scores.py
"""Create Langfuse score configs from the code registry (single source).

Reads the score list from `eval.session_scores.registry.SCORE_CONFIGS` — the
same list run.py posts against — so the dashboard's bounds + descriptions can
never drift from what actually posts. Replaces the old bash + YAML pair.

Reads LANGFUSE_PUBLIC_KEY / LANGFUSE_SECRET_KEY / LANGFUSE_BASE_URL from .env
(or the environment). Idempotent — skips configs that already exist (by name).

Usage:
    uv run python scripts/setup_langfuse_scores.py            # uses .env
    uv run python scripts/setup_langfuse_scores.py --dry-run  # preview only
"""

import base64
import json
import os
import sys
import urllib.request

from pathlib import Path

from eval.session_scores.registry import SCORE_CONFIGS, ScoreConfig

_ENV_KEYS = ("LANGFUSE_PUBLIC_KEY", "LANGFUSE_SECRET_KEY", "LANGFUSE_BASE_URL")


def _load_env() -> None:
    """Populate os.environ with the three Langfuse keys from .env if unset."""
    env_file = Path(__file__).resolve().parent.parent / ".env"
    if not env_file.exists():
        return
    for line in env_file.read_text().splitlines():
        line = line.strip()
        if "=" not in line or line.startswith("#"):
            continue
        key, _, val = line.partition("=")
        key = key.strip()
        if key in _ENV_KEYS and key not in os.environ:
            os.environ[key] = val.strip().strip("'\"")


def _payload(c: ScoreConfig) -> dict:
    """Build the Langfuse score-config API payload for one score."""
    body: dict = {"name": c.name, "dataType": c.data_type, "description": c.description}
    if c.min_value is not None:
        body["minValue"] = c.min_value
    if c.max_value is not None:
        body["maxValue"] = c.max_value
    return body


def _api(base_url: str, auth: str, method: str, body: dict | None = None) -> dict:
    url = f"{base_url.rstrip('/')}/api/public/score-configs"
    if method == "GET":
        url += "?limit=100"
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method)
    req.add_header("Authorization", f"Basic {auth}")
    if data:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req) as resp:  # noqa: S310 - trusted Langfuse host
        return json.loads(resp.read() or "{}")


def main() -> int:
    dry_run = "--dry-run" in sys.argv[1:]
    _load_env()

    public = os.environ.get("LANGFUSE_PUBLIC_KEY")
    secret = os.environ.get("LANGFUSE_SECRET_KEY")
    base_url = os.environ.get("LANGFUSE_BASE_URL", "https://cloud.langfuse.com")
    if not public or not secret:
        print("Set LANGFUSE_PUBLIC_KEY and LANGFUSE_SECRET_KEY in .env", file=sys.stderr)
        return 1

    auth = base64.b64encode(f"{public}:{secret}".encode()).decode()
    try:
        existing = {c["name"] for c in _api(base_url, auth, "GET").get("data", [])}
    except Exception as exc:  # noqa: BLE001 - degrade like the old bash `|| true`
        print(f"Could not list existing configs ({exc}); assuming none", file=sys.stderr)
        existing = set()

    created = skipped = failed = 0
    for c in SCORE_CONFIGS:
        if c.name in existing:
            print(f"  SKIP  {c.name} (already exists)")
            skipped += 1
            continue
        if dry_run:
            print(f"  DRY   {c.name} -> {json.dumps(_payload(c))}")
            continue
        try:
            _api(base_url, auth, "POST", _payload(c))
            print(f"  OK    {c.name}")
            created += 1
        except Exception as exc:  # noqa: BLE001 - report and continue
            print(f"  FAIL  {c.name}: {exc}")
            failed += 1

    print(f"\nDone. created={created} skipped={skipped} failed={failed}")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
