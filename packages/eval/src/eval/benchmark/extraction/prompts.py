"""Prompt registry for the extraction A/B harness.

Prompts live as text files (one per variant) to keep them reviewable as
prompt diffs rather than code diffs, and to let humans iterate without
touching Python.

- `current` — loads the live production sub-agent prompt directly from
  `services/agent/src/agent/prompts/extraction.txt`. The baseline.
- `candidate_v1`, `candidate_v2`, ... — loaded from `prompts/<label>.txt`
  next to this module.

To add a new variant: drop a `prompts/candidate_v<N>.txt` file next to this
module. `PROMPT_LABELS` discovers it automatically.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path


# Production prompt path — anchored on the `packages/` folder rather than counting
# parents (which broke once during a refactor). Walks up until it finds the repo
# marker, then descends into services/.
def _find_repo_root() -> Path:
    for p in Path(__file__).resolve().parents:
        if (p / "pyproject.toml").exists() and (p / "packages").is_dir():
            return p
    raise RuntimeError("could not locate repo root from prompts.py")


_AGENT_PROMPT_PATH = (
    _find_repo_root()
    / "services"
    / "agent"
    / "src"
    / "agent"
    / "prompts"
    / "extraction.txt"
)
_CANDIDATE_DIR = Path(__file__).parent / "prompts"


@lru_cache(maxsize=None)
def get_prompt(label: str) -> str:
    """Return the prompt text for a label. Cached — files are read at most once per process."""
    if label == "current":
        return _AGENT_PROMPT_PATH.read_text()
    candidate_path = _CANDIDATE_DIR / f"{label}.txt"
    if not candidate_path.exists():
        raise KeyError(f"unknown prompt label: {label!r} (no file at {candidate_path})")
    return candidate_path.read_text()


def _discover_candidates() -> tuple[str, ...]:
    if not _CANDIDATE_DIR.is_dir():
        return ()
    return tuple(sorted(p.stem for p in _CANDIDATE_DIR.glob("*.txt")))


PROMPT_LABELS: tuple[str, ...] = ("current",) + _discover_candidates()
