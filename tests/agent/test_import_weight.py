# Guards the agent worker's process-init budget: `langchain_core` optionally
# imports a GPT-2 tokenizer at module scope, which pulls in `transformers` and
# costs `import agent.agent` ~0.4s and 31 MB of RSS — an import every LiveKit
# worker re-pays under `initialize_process_timeout`. See agent/_import_guard.py.
#
# Checks run in a fresh interpreter; the pytest process has already imported
# half this graph, so in-process assertions would prove nothing.

import subprocess
import sys
import textwrap


def _run(src: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, "-c", textwrap.dedent(src)],
        capture_output=True,
        text=True,
        timeout=120,  # a blocked child must fail, not hang CI
    )


def test_importing_agent_does_not_load_transformers() -> None:
    """Importing the agent entrypoint must not pull in transformers."""
    proc = _run(
        """
        import sys
        import agent.agent  # noqa: F401
        print("transformers" if "transformers" in sys.modules else "")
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
