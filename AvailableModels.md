# Available Models & Fallback Configuration

This document covers LLM, STT, and TTS providers supported by LiveKit Agents plugins, the current fallback chain, and known model quirks.

## Current Fallback Chain

The agent uses a `FallbackAdapter` that tries LLMs in order. If the primary times out or errors, it falls to the next.

```
Primary:   OpenAI (gpt-5.6-luna, reasoning_effort: low)  →  8s attempt timeout
Fallback:  Ollama Cloud (gemma4:31b)
```

Chains are declared in `config/models.yaml` and built by
`services/agent/src/agent/model_factory.py`. **That file is the source of truth —
the values reproduced in this section are a convenience copy and can lag it.**

A backend declaring `reasoning_effort` uses the OpenAI Responses API, the only
surface where a reasoning model can call tools, and where `temperature` is
rejected outright. Backends without the key stay on Chat Completions, so the
chain is mixed.

### Sub-agent LLM (extraction, ask_about_content, session summaries, profile regen)

Every single-turn `core.llm` call — not just summaries — runs on this chain:

```
Primary:   OpenAI (gpt-5.6-luna)        →  60s attempt timeout
Fallback:  Ollama Cloud (gemma4:31b-cloud)  →  20s attempt timeout
```

### Current Full Stack

| Component | Provider | Model | Plugin |
|---|---|---|---|
| LLM (primary) | OpenAI | `gpt-5.6-luna` (`reasoning_effort: low`) | `livekit-agents[openai]` |
| LLM (fallback) | Ollama Cloud | `gemma4:31b` | `livekit-agents[openai]` |
| STT | OpenAI | `gpt-transcribe` | `livekit-agents[openai]` |
| TTS (primary) | Kokoro (local) | `tts-1` (voice: `af_heart`) | `livekit-agents[openai]`, `base_url` to Kokoros |
| TTS (fallback) | OpenAI | `gpt-4o-mini-tts` (voice: nova) | `livekit-agents[openai]` |
| VAD | Silero | silero via livekit-local-inference | bundled AgentSession default |
| Embeddings | OpenAI | `text-embedding-3-small` (must match kp's producer) | — |

---

## LLM Options

### OpenAI
- **Plugin:** `livekit-agents[openai]`
- **Models:** `gpt-4.1-mini`, `gpt-4.1`, `gpt-4o`, `gpt-4o-mini`
- **Env:** `OPENAI_API_KEY`
- **Tool calling:** Excellent — reliably respects `tool_choice`

### Ollama Cloud (current fallback)
- **Plugin:** `livekit-agents[openai]` (uses OpenAI-compatible API)
- **Base URL:** `https://ollama.com/v1`
- **Env:** `OLLAMA_API_KEY` (create at https://ollama.com/settings/keys)
- **Recommended params:** `temperature=0.7`, `max_completion_tokens=512`, `parallel_tool_calls=False`
- **Available cloud models** (see https://ollama.com/search?c=cloud):
  - `nemotron-3-super` (120b MoE, 12b active) — strong agentic/tool-use, configurable reasoning
  - `nemotron-3-nano` (30b MoE, 3.5b active) — fastest, 1M context, good for low-latency
  - `qwen3.5` (0.8b–122b) — multimodal, vision + thinking
  - `devstral-small-2` (24b) — tool use and code editing
  - `glm-5` (744b total, 40b active) — reasoning, 128K context
  - `glm-4.7` — 198K context, strong tool-use
  - `deepseek-v3.2` — reasoning and efficiency
  - `cogito-2.1` (671b) — MIT licensed

#### Known Issues (Ollama Cloud)

- **Qwen 3.x thinking mode breaks voice greeting:** Qwen 3 models use `<think>...</think>` tags for reasoning. LiveKit strips these tokens (`strip_thinking_tokens` in `livekit/agents/llm/utils.py`), but if the model spends all its `max_completion_tokens` on thinking before producing visible output, TTS receives nothing. Symptom: agent doesn't greet on connect, only responds after user speaks first. **Fix:** Switch to a non-thinking model (e.g. `nemotron-3-super`) or increase `max_completion_tokens`.
- **`tool_choice=none` not reliably respected:** Many open-source models ignore `tool_choice=none`, causing spurious tool calls. You may see: `received a tool call with tool_choice set to 'none', ignoring`. Larger parameter sizes (32b+) tend to follow tool instructions better.

### Groq LLM
- **Plugin:** `livekit-agents[groq]`
- **Default model:** `openai/gpt-oss-20b`
- **Env:** `GROQ_API_KEY`
- **Setup:** `groq.LLM(model="openai/gpt-oss-20b")`
- **Pros:** Very fast inference (custom LPU hardware), 1000 tps
- **Available models:** `openai/gpt-oss-20b`, `openai/gpt-oss-120b`, `llama-3.3-70b-versatile`, `llama-3.1-8b-instant`, `meta-llama/llama-4-scout-17b-16e-instruct`, `moonshotai/kimi-k2-instruct`, `qwen/qwen3-32b`

#### Known Issues

- Free tier TPM limits may be too low for this agent's workload (a single session easily exceeds it). Use as fallback, not primary.

### Google
- **Plugin:** `livekit-agents[google]`
- **Models:** Gemini family
- **Env:** `GOOGLE_API_KEY`

### Cerebras
- **Plugin:** `livekit-agents[cerebras]`
- **Pros:** Fast inference on open-source models

---

## STT (Speech-to-Text) Options

### Groq STT (not current — kept for the documented revert)
- **Plugin:** `livekit-agents[groq]`
- **Model:** `whisper-large-v3`, `whisper-large-v3-turbo`
- **Env:** `GROQ_API_KEY`
- **Setup:** `groq.STT(model="whisper-large-v3-turbo")`
- **Pros:** Very fast Whisper inference via Groq's hardware

### Deepgram
- **Plugin:** `livekit-agents[deepgram]`
- **Env:** `DEEPGRAM_API_KEY`
- **Models:**
  - `deepgram/flux-general` — English only
  - `deepgram/nova-3` — multilingual (recommended)
  - `deepgram/nova-3-medical` — medical domain
  - `deepgram/nova-2` — multilingual
  - `deepgram/nova-2-conversationalai` — optimized for conversation
  - `deepgram/nova-2-phonecall` — phone call optimized
- **Setup:** `deepgram.STT(model="nova-3")`
- **Features:** Keyterm boosting, speaker diarization, phrase-based endpointing

### AssemblyAI
- **Plugin:** `livekit-agents[assemblyai]`
- **Env:** `ASSEMBLYAI_API_KEY`

---

## TTS (Text-to-Speech) Options

### OpenAI TTS (current fallback; Kokoro is primary)
- **Plugin:** `livekit-agents[openai]`
- **Default model:** `gpt-4o-mini-tts`
- **Voices:** `ash`, `nova`, `alloy`, `echo`, `fable`, `onyx`, `shimmer`
- **Env:** `OPENAI_API_KEY`
- **Setup:** `openai.TTS(voice="nova")`
- **Features:** Supports tone/style instructions (not available on `tts-1` / `tts-1-hd`)

### Groq TTS
- **Plugin:** `livekit-agents[groq]`
- **Model:** `playai-tts`
- **Default voice:** `Arista-PlayAI`
- **Env:** `GROQ_API_KEY`
- **Setup:** `groq.TTS(model="playai-tts", voice="Arista-PlayAI")`
- **Pros:** Fast, uses same API key as Groq STT/LLM

### ElevenLabs
- **Plugin:** `livekit-agents[elevenlabs]`
- **Env:** `ELEVEN_API_KEY`
- **Models:**
  - `eleven_flash_v2_5` — multilingual, fast (default)
  - `eleven_turbo_v2_5` — multilingual, higher quality
  - `eleven_multilingual_v2` — best quality multilingual
- **Setup:** `elevenlabs.TTS(model="eleven_flash_v2_5")`
- **Features:** Voice stability/similarity controls, SSML, speed adjustment

### Cartesia
- **Plugin:** `livekit-agents[cartesia]`
- **Env:** `CARTESIA_API_KEY`
- **Models:**
  - `cartesia/sonic-3` — 40+ languages (default)
  - `cartesia/sonic-2` — multilingual
  - `cartesia/sonic-turbo` — fastest
  - `cartesia/sonic` — standard
- **Setup:** `cartesia.TTS(model="sonic-3")`
- **Features:** Emotion controls (beta), custom pronunciation via SSML, speed/volume controls

---

## VAD (Voice Activity Detection)

### Silero (current, always local)
- **Plugin:** `livekit-agents[silero]`
- **Setup:** `silero.VAD.load()` (prewarmed at process startup)
- **Note:** This is always local/open-source, no API key needed

---

## Cost-Effective Combinations

### All-Groq Stack
```python
AgentSession(
    stt=groq.STT(model="whisper-large-v3-turbo"),
    llm=groq.LLM(model="openai/gpt-oss-20b"),
    tts=groq.TTS(model="playai-tts", voice="Arista-PlayAI"),
    vad=silero.VAD.load(),
)
```
Single API key, fast inference, open-source models. Note: Groq free tier TPM limits may be too low for LLM.

### Ollama Cloud + Groq + OpenAI (historical — the pre-gpt-transcribe stack)
```python
AgentSession(
    stt=groq.STT(model="whisper-large-v3-turbo"),
    llm=FallbackAdapter([
        openai.LLM(model="nemotron-3-super", base_url="https://ollama.com/v1"),
        groq.LLM(model="openai/gpt-oss-20b"),
        openai.LLM(model="gpt-4.1-mini"),
    ]),
    tts=openai.TTS(voice="nova"),
    vad=silero.VAD.load(),
)
```
Open-source primary LLM with reliable fallbacks, Groq for STT, OpenAI for TTS.

### Fully Self-Hosted (Ollama local)
```python
AgentSession(
    stt=groq.STT(model="whisper-large-v3-turbo"),  # still cloud, or use local Whisper
    llm=openai.LLM.with_ollama(model="llama3.1"),
    tts=openai.TTS(voice="nova"),  # still cloud
    vad=silero.VAD.load(),
)
```
LLM runs locally, but STT/TTS still require cloud providers (no fully local LiveKit plugins for these yet).
