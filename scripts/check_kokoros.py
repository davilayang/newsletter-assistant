"""Check that a Kokoros TTS server still honours the contract the agent relies on.

Run it before bumping the pinned Kokoros image digest in docker-compose.yml:

    # against a running server (prod: on the host, port 8880)
    uv run python scripts/check_kokoros.py --url http://127.0.0.1:8880/v1

    # against a candidate image, started and removed by the script
    uv run python scripts/check_kokoros.py --image ghcr.io/lucasjinreal/kokoros@sha256:<digest>

Checks:
  1. every Kokoro voice in config/models.yaml (`tts.voice`, `coach_voice.kokoro`)
     returns real speech, not the short fixed scrap a voice that fails
     phonemisation still answers with HTTP 200
  2. `"stream": true` answers `audio/pcm`, and the first audio of a multi-clause
     sentence arrives well before the last (the agent's clause streaming)
  3. the PCM's speech rate is plausible at the 24 kHz the LiveKit openai plugin
     assumes, so a sample-rate change shows up as too-fast or too-slow speech

Timings are printed for information. They only mean something on the prod
host: a laptop or CI runner has a different CPU.

Exit 0 = all checks pass, 1 = a check failed, 2 = server unreachable.
"""

import argparse
import http.client
import json
import socket
import subprocess
import sys
import time
import urllib.parse
import urllib.request

from core.config_loaders import load_models

SAMPLE_RATE = 24_000  # livekit.plugins.openai.tts SAMPLE_RATE; mono, 16-bit
SHORT = "The Batch this week leads with a new open model that beats GPT on coding benchmarks."
LONG = (
    "The headline is that Anthropic released a smaller reasoning model, and the "
    "authors argue it changes the economics of running agents locally, because "
    "inference cost drops by roughly four times while accuracy on SWE-bench stays "
    "within two points."
)
# ponytail: speech-rate band catches a halved/doubled sample rate (e.g. 48 kHz),
# not 22.05 vs 24 kHz; measured af_heart is ~2.3-2.6 words/s.
WORDS_PER_S = (1.5, 3.8)


def speech(
    base: str, voice: str, text: str, stream: bool
) -> tuple[str, float, float, bytes]:
    """POST /audio/speech; return (content type, first-chunk s, total s, body)."""
    u = urllib.parse.urlsplit(base)
    conn = http.client.HTTPConnection(
        u.hostname or "127.0.0.1", u.port or 80, timeout=60
    )
    body: dict[str, object] = {
        "model": "tts-1",
        "voice": voice,
        "input": text,
        "response_format": "pcm",
    }
    if stream:
        body["stream"] = True
    t0 = time.perf_counter()
    conn.request(
        "POST",
        u.path.rstrip("/") + "/audio/speech",
        json.dumps(body),
        {"Content-Type": "application/json"},
    )
    resp = conn.getresponse()
    if resp.status != 200:
        raise RuntimeError(f"HTTP {resp.status}: {resp.read()[:200]!r}")
    data, first = b"", None
    while chunk := resp.read1(65536):
        first = first if first is not None else time.perf_counter() - t0
        data += chunk
    return (
        resp.getheader("content-type", ""),
        first or 0.0,
        time.perf_counter() - t0,
        data,
    )


def run_checks(base: str) -> bool:
    cfg = load_models()
    voices = {cfg["tts"]["voice"], (cfg.get("coach_voice") or {}).get("kokoro")} - {
        None
    }
    ok = True

    def report(passed: bool, msg: str) -> None:
        nonlocal ok
        ok &= passed
        print(f"{'PASS' if passed else 'FAIL'}  {msg}")

    for voice in sorted(voices):
        ctype, _, total, pcm = speech(base, voice, SHORT, stream=False)
        secs = len(pcm) / 2 / SAMPLE_RATE
        report(
            secs >= 2.0,
            f"voice {voice}: {secs:.2f}s of audio ({total:.2f}s to synthesise)",
        )

    voice = cfg["tts"]["voice"]
    ctype, first, total, pcm = speech(base, voice, LONG, stream=True)
    report(ctype.startswith("audio/pcm"), f"stream:true content-type is {ctype!r}")
    report(
        first < 0.8 * total,
        f"stream:true first audio {first:.2f}s vs complete {total:.2f}s (clause streaming)",
    )
    secs = len(pcm) / 2 / SAMPLE_RATE
    rate = len(LONG.split()) / secs if secs else 0.0
    report(
        WORDS_PER_S[0] <= rate <= WORDS_PER_S[1],
        f"speech rate {rate:.2f} words/s at {SAMPLE_RATE} Hz (expect {WORDS_PER_S})",
    )
    return ok


def wait_ready(base: str, timeout_s: float = 120) -> bool:
    deadline = time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        try:
            urllib.request.urlopen(base.rstrip("/") + "/audio/voices", timeout=2)
            return True
        except OSError:
            time.sleep(1)
    return False


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    src = ap.add_mutually_exclusive_group(required=True)
    src.add_argument(
        "--url", help="base URL of a running server, e.g. http://127.0.0.1:8880/v1"
    )
    src.add_argument("--image", help="image ref to start, check and remove")
    args = ap.parse_args()

    container = None
    base = args.url
    if args.image:
        port = free_port()
        container = subprocess.run(
            [
                "docker",
                "run",
                "-d",
                "--rm",
                "-p",
                f"127.0.0.1:{port}:3000",
                args.image,
                "openai",
            ],
            check=True,
            capture_output=True,
            text=True,
        ).stdout.strip()
        base = f"http://127.0.0.1:{port}/v1"
    try:
        if not wait_ready(base, 120 if container else 5):
            print(f"server at {base} not reachable", file=sys.stderr)
            return 2
        return 0 if run_checks(base) else 1
    finally:
        if container:
            subprocess.run(["docker", "stop", container], capture_output=True)


if __name__ == "__main__":
    sys.exit(main())
