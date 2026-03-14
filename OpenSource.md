# Open-Source & Alternative Model Options

This document covers alternative LLM, STT, and TTS providers supported by LiveKit Agents plugins, focusing on open-source and cost-effective options beyond the defaults. Currently using Ollama Cloud (qwen3.5) for LLM, Groq for STT, and OpenAI for TTS.

## Current Configuration

```python
# services/agent/src/agent/agent.py
agent_session = AgentSession(
    stt=groq.STT(model="whisper-large-v3"),
    llm=openai.LLM(
        model="qwen3.5",
        base_url="https://ollama.com/v1",
        api_key=settings.ollama_api_key,
        temperature=0.7,
        max_completion_tokens=512,
        parallel_tool_calls=False,
    ),
    tts=openai.TTS(voice="nova"),
    vad=ctx.proc.userdata["vad"],  # silero VAD (always local)
)
```

---

## LLM Options

### OpenAI
- **Plugin:** `livekit-agents[openai]`
- **Models:** `gpt-4.1-mini`, `gpt-4.1`, `gpt-4o`, `gpt-4o-mini`
- **Env:** `OPENAI_API_KEY`
- **Tool calling:** Excellent — reliably respects `tool_choice`

### Ollama Cloud (current)
- **Plugin:** `livekit-agents[openai]` (uses OpenAI-compatible API)
- **Base URL:** `https://ollama.com/v1`
- **Env:** `OLLAMA_API_KEY` (create at https://ollama.com/settings/keys)
- **Recommended params:** `temperature=0.7`, `max_completion_tokens=512`, `parallel_tool_calls=False`
- **Available cloud models** (see https://ollama.com/search?c=cloud):
  - `qwen3.5` (0.8b–122b) — multimodal, vision + thinking
  - `qwen3-coder-next` — coding/agentic
  - `qwen3-vl` (2b–235b) — vision-language
  - `devstral-small-2` (24b) — tool use and code editing
  - `ministral-3` (3b–14b) — edge deployment
  - `glm-5` (744b total, 40b active) — reasoning
  - `deepseek-v3.2` — reasoning and efficiency
  - `nemotron-3-super` (120b) — MoE, 12b active
  - `cogito-2.1` (671b) — MIT licensed
- **Known issues:**
  - Many open-source models do NOT reliably respect `tool_choice=none`, causing spurious tool calls. You may see errors like: `received a tool call with tool_choice set to 'none', ignoring`
  - Larger parameter sizes (32b+) tend to follow tool instructions better
  - Best candidates for tool-calling: `qwen3.5` (larger sizes), `devstral-small-2`

### Ollama (self-hosted)
- **Plugin:** `livekit-agents[openai]`
- **Base URL:** `http://localhost:11434/v1` (default)
- **Setup:** `openai.LLM.with_ollama(model="llama3.1")` or use `openai.LLM(model="...", base_url="http://localhost:11434/v1")`
- **No API key needed** for local
- **Models:** Any model pulled locally via `ollama pull <model>`

### Groq LLM
- **Plugin:** `livekit-agents[groq]`
- **Default model:** `llama-3.3-70b-versatile`
- **Env:** `GROQ_API_KEY`
- **Setup:** `groq.LLM(model="llama-3.3-70b-versatile")`
- **Pros:** Very fast inference (custom LPU hardware)

### Google
- **Plugin:** `livekit-agents[google]`
- **Models:** Gemini family
- **Env:** `GOOGLE_API_KEY`

### Cerebras
- **Plugin:** `livekit-agents[cerebras]`
- **Pros:** Fast inference on open-source models

---

## STT (Speech-to-Text) Options

### Groq STT (current)
- **Plugin:** `livekit-agents[groq]`
- **Model:** `whisper-large-v3` (current), `whisper-large-v3-turbo`
- **Env:** `GROQ_API_KEY`
- **Setup:** `groq.STT(model="whisper-large-v3")`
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

### OpenAI TTS (current)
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
    llm=groq.LLM(model="llama-3.3-70b-versatile"),
    tts=groq.TTS(model="playai-tts", voice="Arista-PlayAI"),
    vad=silero.VAD.load(),
)
```
Single API key, fast inference, open-source models.

### Ollama Cloud + Groq (current)
```python
AgentSession(
    stt=groq.STT(model="whisper-large-v3"),
    llm=openai.LLM(
        model="qwen3.5",
        base_url="https://ollama.com/v1",
        api_key=settings.ollama_api_key,
        temperature=0.7,
        max_completion_tokens=512,
        parallel_tool_calls=False,
    ),
    tts=openai.TTS(voice="nova"),
    vad=silero.VAD.load(),
)
```
Open-source LLM via Ollama Cloud, Groq for STT, OpenAI for TTS.

### Fully Self-Hosted (Ollama local)
```python
AgentSession(
    stt=groq.STT(model="whisper-large-v3"),  # still cloud, or use local Whisper
    llm=openai.LLM.with_ollama(model="llama3.1"),
    tts=openai.TTS(voice="nova"),  # still cloud
    vad=silero.VAD.load(),
)
```
LLM runs locally, but STT/TTS still require cloud providers (no fully local LiveKit plugins for these yet).
