# src/core/config.py
# Application settings loaded from environment / .env file.
#
# Filesystem layout is centralised here too: see `settings.paths` for every
# data/ and config/ path used by the project. Override the two roots via
# DATA_DIR / CONFIG_DIR env vars (containers MUST set these explicitly).

from dataclasses import dataclass
from functools import cached_property
from pathlib import Path
from typing import Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


def _detect_project_root() -> Path:
    """Find the repo root by walking up from CWD.

    Prefer a `.git` directory (unambiguous workspace root). Fall back to the
    first `pyproject.toml` found (handles containers without `.git`).

    Why not Path(__file__).parents[N]: once `core` is installed into a venv
    (`.venv/lib/python3.x/site-packages/core/config.py`), parents[4] is
    `.venv/lib/python3.x` — nowhere near the repo. CWD-walking works for both
    `uv run` (cwd = repo root) and containers (cwd = /app, where pyproject.toml
    lives). Containers should still set DATA_DIR/CONFIG_DIR explicitly; this is
    a safety net, not a substitute.

    Why `.git` before pyproject.toml: each workspace member has its own
    pyproject.toml, so a bare pyproject.toml walk lands on the sub-package
    when invoked from inside one (e.g. `cd packages/core && uv run …`).
    """
    cwd = Path.cwd().resolve()
    for candidate in (cwd, *cwd.parents):
        if (candidate / ".git").exists():
            return candidate
    for candidate in (cwd, *cwd.parents):
        if (candidate / "pyproject.toml").is_file():
            return candidate
    return cwd  # last resort — caller should have set DATA_DIR/CONFIG_DIR


# TODO:
# - SecretStr for API keys + tokens (use `.get_secret_value()` at call site)
# - Push more validation into field_validators so downstream callers can
#   trust the type instead of re-checking.
class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", extra="ignore", populate_by_name=True
    )

    # LiveKit
    livekit_url: str = ""
    livekit_api_key: str = ""
    livekit_api_secret: str = ""

    # STT / TTS (Groq)
    groq_api_key: str = ""

    # LLM
    openai_api_key: str = ""
    anthropic_api_key: str = ""
    ollama_api_key: str = ""

    inject_topic_card: bool = Field(
        default=False,
        description="Append the prepared per-content Topic Card as a per-turn "
        "system message. Default off — a card-ablation eval (0.46.7) found the "
        "system-role card structurally out-ranks the tool-role source and "
        "suppresses verified ask_about_content retrieval; it never enriched. "
        "Flip on only to A/B the historical behaviour.",
    )

    inject_profile_card: bool = Field(
        default=False,
        description="Append the user Profile Card as a per-turn system message. "
        "Default off — the profile was injected as top-authority system memory "
        "for a long time with no evidence it helped and the same authority-"
        "inversion risk proven for the Topic Card (a system-role block out-ranks "
        "the tool-role source). Flip INJECT_PROFILE_CARD=true to restore the "
        "historical always-on injection (the A/B baseline for the "
        "personalization-revamp ablation eval).",
    )

    # Content fetcher — fetching itself runs in kp's standalone service.
    # Per-tier API keys (jina, rapidapi, tavily, llamaparse, youtube proxy)
    # live in kp's env, not NA's.
    fetcher_url: str = Field(
        default="http://kp-fetcher:8000",
        description=(
            "Base URL for kp's standalone fetcher service. NA dispatches "
            "article/arxiv/youtube/medium/pdf/facebook/podcast URLs to "
            "`POST {fetcher_url}/v1/fetch`. Default targets the kp-fetcher "
            "alias on the shared `kos-network` Docker network; override "
            "locally with e.g. http://localhost:8001."
        ),
    )

    # Vector store — shared Chroma populated by knowledge-pipeline's
    # populate_vector_store producer. NA is a read-only consumer: it embeds
    # queries with chroma_embedding_model and reads the producer-written
    # collections. The model string MUST match the producer's (vectors of a
    # different model/dim make distance math garbage).
    chroma_host: str = Field(
        default="chroma",
        description=(
            "Host of the shared Chroma HTTP server. `chroma` resolves on the "
            "kos-network Docker network in compose; `localhost` for a local "
            "run against a tunnelled/forwarded server."
        ),
    )
    chroma_port: int = Field(
        default=8000,
        description="Port of the shared Chroma HTTP server.",
    )
    chroma_embedding_model: str = Field(
        default="text-embedding-3-small",
        description=(
            "OpenAI embedding model NA uses to embed recall queries. Must "
            "match the producer's embedding model — the producer writes "
            "pre-computed vectors and NA queries with query_embeddings=."
        ),
    )

    # Frontend
    storage_secret: str = ""  # signs NiceGUI browser session cookies

    extraction_narrative_prompt_label: str = Field(
        default="narrative_v1",
        description=(
            "Picks which file in `packages/core/src/core/prompts/extraction/` "
            "the narrative call of the three-call extraction loads. The "
            "narrative call produces the markdown sections returned to the "
            "voice agent as the tool result."
        ),
    )
    extraction_topic_card_prompt_label: str = Field(
        default="topic_card_v1",
        description=(
            "Picks which file in `packages/core/src/core/prompts/extraction/` "
            "the Topic Card call of the three-call extraction loads. The "
            "Topic Card call produces a `TopicCard` pydantic instance via "
            "structured output (`core.llm.call_structured`); persisted to "
            "`corpus.topic_attrs`."
        ),
    )
    extraction_followups_prompt_label: str = Field(
        default="followups_v1",
        description=(
            "Picks which file in `packages/core/src/core/prompts/extraction/` "
            "the follow-up questions call of the three-call extraction loads. "
            "Produces a `Followups` pydantic instance (4–6 questions) via "
            "structured output; published as chip suggestions to the frontend."
        ),
    )
    main_agent_prompt_label: str = Field(
        default="v9",
        description=(
            "Picks which file in `packages/core/src/core/prompts/main_agent/` "
            "the agent loads at boot. Path resolves at import time; change "
            "requires process restart. Default moved v8 -> v9: v9 drops v8's "
            "mandated end-of-turn closer and replaces its spoken-length budget "
            "with a delivery-unit contract — one idea plus at most one "
            "specific, then stop, with the rest queued rather than cut. "
            "REQUIRES `reasoning_effort: high` in config/models.yaml; at low "
            "effort these rules measure worse than the baseline. Set v8 to A/B."
        ),
    )
    session_summary_prompt_label: str = Field(
        default="v1",
        description=(
            "Picks which file in "
            "`packages/core/src/core/prompts/session_summary/` the "
            "post-session summariser loads "
            "(`services/agent/src/agent/memory/summarize.py`)."
        ),
    )
    articulation_coach_prompt_label: str = Field(
        default="coach_v1",
        description=(
            "Picks which file in `packages/core/src/core/prompts/articulation/` "
            "the apply-coaching AgentTask loads as its instructions."
        ),
    )
    ask_about_content_prompt_label: str = Field(
        default="v3",
        description=(
            "Picks which file in "
            "`packages/core/src/core/prompts/ask_about_content/` the "
            "`ask_about_content` tool loads as its source-only base instruction "
            "(`compose_answer_instruction`). Only `v3` is maintained: `v2` and "
            "`base_v1` still describe a field named `claims`, which the answer "
            "schema renamed to `statements`. Their citations do not vanish — "
            "structured output binds the live schema, so the model emits "
            "`statements` regardless — but every rule in them that reasons about "
            '"claims" points at a name the schema no longer uses, and the effect '
            "on answer quality is unmeasured."
        ),
    )

    # Phase 2: Neo4j
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""

    notion_integration_token: str = Field(
        default="",
        description=(
            "kp_queue source: Notion integration token. Reuses kp's value "
            "so both repos share one integration. Required together with "
            "notion_queue_db_id and notion_queue_data_source_id — partial "
            "config is rejected at boot by _validate_notion_config."
        ),
    )
    notion_queue_db_id: str = Field(
        default="",
        description="kp_queue source: Notion Queue database id. See notion_integration_token.",
    )
    notion_queue_data_source_id: str = Field(
        default="",
        description=(
            "kp_queue source: Notion Queue data-source id (Notion 2025 API "
            "scopes queries to a data source under a database). See "
            "notion_integration_token."
        ),
    )

    sibling_data_dir: Path | None = Field(
        default=None,
        alias="SIBLING_DATA_DIR",
        description=(
            "Path to a sibling repo's `data/` directory (currently kp's). "
            "When set, registers the `kp_queue_cache` fetcher tier (reads "
            "`<sibling_data_dir>/queue.db`) AND is RO-bind-mounted into NA's "
            "datasette under the `tools` compose profile. Validated at boot: "
            "`queue.db` must exist inside it."
        ),
    )

    @field_validator("sibling_data_dir")
    @classmethod
    def _validate_sibling_data_dir(cls, v: Path | None) -> Path | None:
        if v is None:
            return v
        resolved = v.expanduser().resolve()
        queue_db = resolved / "queue.db"
        if not queue_db.exists():
            raise ValueError(
                f"SIBLING_DATA_DIR is set ({resolved}) but `{queue_db}` is "
                "missing. Point SIBLING_DATA_DIR at the directory containing "
                "kp's queue.db, or unset it to disable the kp_queue source."
            )
        return resolved

    @property
    def kp_queue_db_path(self) -> str:
        """Derived: ``<sibling_data_dir>/queue.db`` when set, else empty
        string. Single env var (``SIBLING_DATA_DIR``) drives both the
        fetcher tier and the datasette bind-mount."""
        if self.sibling_data_dir is None:
            return ""
        return str(self.sibling_data_dir / "queue.db")

    @property
    def wiki_dir(self) -> Path | None:
        """Derived: ``<sibling_data_dir>/wiki`` when set, else None. kp's
        synthesized entity-wiki dir (rendered pages + ``_index/resolve.json``)
        that recall reads. Unlike queue.db this is NOT boot-validated — the wiki
        is optional (absent before kp's first sweep); the recall adapter
        degrades to no wiki hits when it's missing."""
        if self.sibling_data_dir is None:
            return None
        return self.sibling_data_dir / "wiki"

    # ── Filesystem roots ──────────────────────────────────────────────────
    data_dir: Path = Field(
        default_factory=lambda: _detect_project_root() / "data",
        description=(
            "Root of all SQLite DBs / ChromaDB / notes. "
            "Defaults to <repo-root>/data via cwd-walk; CONTAINERS MUST set "
            "explicitly (e.g. DATA_DIR=/app/data) — the cwd-walk fallback "
            "may be wrong."
        ),
    )
    config_dir: Path = Field(
        default_factory=lambda: _detect_project_root() / "config",
        description=(
            "Root of all YAML config files. Defaults to <repo-root>/config; "
            "containers MUST set explicitly."
        ),
    )
    creds_dir: Path = Field(
        default_factory=lambda: _detect_project_root() / "creds",
        description=(
            "Root of Gmail OAuth secrets + token cache. Defaults to "
            "<repo-root>/creds; containers MUST set explicitly."
        ),
    )

    @model_validator(mode="after")
    def _validate_notion_config(self) -> Self:
        """Fail fast if the three Notion env vars are partially set.

        All three together → kp_queue source is fully wired.
        All three empty → kp_queue source disables gracefully.
        Anything in between is a misconfig that would surface as a 401 /
        404 at first listing instead of at boot; raise here so the env
        gets fixed before the agent starts taking voice traffic.
        """
        notion_vars = (
            self.notion_integration_token,
            self.notion_queue_db_id,
            self.notion_queue_data_source_id,
        )
        if any(notion_vars) and not all(notion_vars):
            raise ValueError(
                "Notion env partially configured — set ALL of "
                "NOTION_INTEGRATION_TOKEN / NOTION_QUEUE_DB_ID / "
                "NOTION_QUEUE_DATA_SOURCE_ID, or unset all three to "
                "disable the kp_queue source."
            )
        return self

    @model_validator(mode="after")
    def _resolve_paths(self) -> Self:
        # Force absolute paths so downstream Path arithmetic is unambiguous.
        self.data_dir = self.data_dir.expanduser().resolve()
        self.config_dir = self.config_dir.expanduser().resolve()
        self.creds_dir = self.creds_dir.expanduser().resolve()
        return self

    @cached_property
    def paths(self) -> "Paths":
        return Paths(
            data=self.data_dir,
            config=self.config_dir,
            creds=self.creds_dir,
        )


@dataclass(frozen=True)
class Paths:
    """Filesystem layout map. Access via `settings.paths`.

    Every data/ or config/ path referenced anywhere in the codebase lives here
    so a single env-var pair (DATA_DIR / CONFIG_DIR) flips the whole layout.
    """

    data: Path
    config: Path
    creds: Path

    # ── data/ ─────────────────────────────────────────────────────────────
    @property
    def corpus_db(self) -> Path:
        return self.data / "corpus.db"

    @property
    def sessions_db(self) -> Path:
        return self.data / "sessions.db"

    @property
    def user_model_db(self) -> Path:
        return self.data / "user_model.db"

    @property
    def chroma(self) -> Path:
        return self.data / "chroma"

    @property
    def notes_dir(self) -> Path:
        return self.data / "notes"

    @property
    def briefs_dir(self) -> Path:
        return self.data / "briefs"

    # ── config/ ───────────────────────────────────────────────────────────
    @property
    def models_yaml(self) -> Path:
        return self.config / "models.yaml"

    @property
    def subscriptions_yaml(self) -> Path:
        return self.config / "subscriptions.yaml"

    @property
    def speech_replacements_yaml(self) -> Path:
        return self.config / "speech_replacements.yaml"

    @property
    def stt_rewrites_yaml(self) -> Path:
        return self.config / "stt_rewrites.yaml"

    @property
    def quick_replies_yaml(self) -> Path:
        return self.config / "quick_replies.yaml"

    @property
    def themes_dir(self) -> Path:
        return self.config / "themes"

    @property
    def help_yaml(self) -> Path:
        return self.config / "help.yaml"

    @property
    def stop_yaml(self) -> Path:
        return self.config / "stop.yaml"

    @property
    def relations_yaml(self) -> Path:
        return self.config / "relations.yaml"

    # ── creds/ ────────────────────────────────────────────────────────────
    @property
    def gmail_credentials_json(self) -> Path:
        return self.creds / "gmail" / "credentials.json"

    @property
    def gmail_token_json(self) -> Path:
        return self.creds / "gmail" / "token.json"


settings = Settings()
