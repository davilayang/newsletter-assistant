# Guards the agent worker's process-init budget.
#
# LiveKit forks every idle/job worker from a forkserver that does not preload
# this repo's entrypoint, so each child re-imports `agent.agent` and pays that
# import inside `initialize_process_timeout`. On 2026-08-25 that budget was
# blown and the idle pool respawn-looped for five minutes.
#
# `langchain_core.language_models.base` does a module-scope
# `try: from transformers import GPT2TokenizerFast`, which succeeds here
# (transformers is a hard dependency of livekit-plugins-turn-detector) and
# eagerly drags in torch — ~1.3s locally, ~5s on the production VM — for a
# GPT-2 tokenizer fallback ChatOpenAI never reaches (it counts with tiktoken).
#
# The checks run in a fresh interpreter: the pytest process has already
# imported half of this graph, so in-process assertions would prove nothing.

import subprocess
import sys
import textwrap


def _run(src: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(src)],
        capture_output=True,
        text=True,
        # The child does a full `import agent.agent`, which constructs
        # AgentServer at module scope. Turn a hang into a failure.
        timeout=120,
    )


def test_importing_agent_does_not_load_transformers() -> None:
    """Importing the agent entrypoint must not pull in transformers/torch."""
    proc = _run(
        """
        import sys
        import agent.agent  # noqa: F401
        print(",".join(m for m in ("transformers", "torch") if m in sys.modules))
        """
    )
    assert proc.returncode == 0, proc.stderr
    assert (
        proc.stdout.strip() == ""
    ), f"agent.agent eagerly imported {proc.stdout.strip()} at module scope"


def test_transformers_still_importable_after_agent_import() -> None:
    """The finder must be removed again, not left installed.

    livekit-plugins-turn-detector genuinely needs `transformers`
    (`AutoTokenizer`, imported inside `_EUORunnerBase.initialize()`). A guard
    that stayed on `sys.meta_path` would break turn detection.
    """
    proc = _run(
        """
        import agent.agent  # noqa: F401
        from transformers import AutoTokenizer  # noqa: F401
        print("ok")
        """
    )
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "ok"
