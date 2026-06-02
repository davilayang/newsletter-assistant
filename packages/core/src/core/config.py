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
# Use Field https://pydantic.dev/docs/validation/latest/concepts/fields/
# Use SecretStr and  `.get_secret_value()`
# Fix validation: check here, skip checking in the downstream consumer
# Overall, better integration with pydantic api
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

    # Content fetcher
    youtube_proxy_url: str = (
        ""  # optional — SOCKS proxy for YouTube (cloud IP workaround)
    )
    jina_api_key: str = ""  # optional — higher rate limits on Jina Reader
    rapidapi_key: str = ""  # required for Tier 2 (mediumapi.com)
    tavily_api_key: str = ""  # optional — Tavily Extract for generic URLs

    # LlamaParse (LlamaCloud) — third-party PDF extraction.
    llama_cloud_api_key: str = ""
    llama_cloud_base_url: str = "https://api.cloud.eu.llamaindex.ai"
    llama_parse_tier_arxiv: str = "agentic_plus"
    llama_parse_tier_pdf: str = "cost_effective"

    # Frontend
    storage_secret: str = ""  # signs NiceGUI browser session cookies

    # Extraction sub-agent prompt — picks which file in
    # `core.prompts.extraction/` the runtime sub-agent loads. See
    # `packages/core/src/core/prompts/README.md` for the labelled history.
    extraction_prompt_label: str = "v4"

    # Main agent (voice loop) prompt — picks which file in
    # `core.prompts.main_agent/<label>.md` the agent loads at boot.
    # Path resolves at import time; change requires process restart.
    main_agent_prompt_label: str = "v3"

    # Post-session summary prompt — picks which file in
    # `core.prompts.session_summary/<label>.md` the summariser loads
    # (consumed by `services/agent/src/agent/memory/summarize.py`).
    session_summary_prompt_label: str = "v1"

    # Phase 2: Neo4j
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""

    # Notion (kp_queue subscription source — reads kp's Notion Queue DB).
    # Reuse the same values kp's triage / extract pipelines use; sharing
    # the .env keeps a single integration token across both repos.
    notion_integration_token: str = ""
    notion_queue_db_id: str = ""
    notion_queue_data_source_id: str = ""

    # kp_queue_cache fetcher tier — reads kp's local SQLite extraction cache
    # to short-circuit fetch_and_cache when kp has already extracted a URL.
    # Empty → the kp_queue_cache tier is silently dropped from any chain it
    # appears in (matches the rapidapi / tavily missing-key behaviour). When
    # set, the field validator below asserts the file exists so a typo
    # surfaces at boot rather than as silent tier-drop at request time.
    kp_queue_db_path: str = ""

    @field_validator("kp_queue_db_path")
    @classmethod
    def _validate_kp_queue_db_path(cls, v: str) -> str:
        if not v:
            return v
        # Mirror the path resolution the runtime fetcher does
        # (knowledge.fetcher.kp_queue._connect_ro) so symlink/relative-path
        # behaviour is consistent across validation and runtime.
        resolved = Path(v).expanduser().resolve()
        if not resolved.exists():
            raise ValueError(
                f"KP_QUEUE_DB_PATH points at a missing file: {resolved}. "
                "Either unset the env var (disables kp_queue_cache tier) or "
                "fix the path."
            )
        return v

    # ── Filesystem roots ──────────────────────────────────────────────────
    # Override via DATA_DIR / CONFIG_DIR / CREDS_DIR env. In containers these
    # MUST be set explicitly (e.g. DATA_DIR=/app/data) — the cwd-walk fallback
    # may be wrong.
    data_dir: Path = Field(default_factory=lambda: _detect_project_root() / "data")
    config_dir: Path = Field(default_factory=lambda: _detect_project_root() / "config")
    creds_dir: Path = Field(default_factory=lambda: _detect_project_root() / "creds")

    # Backwards-compatible env alias so existing CODEBASES_DIR=… keeps working.
    # Read via settings.paths.codebases (falls back to data/codebases when unset).
    codebases_dir_override: Path | None = Field(default=None, alias="CODEBASES_DIR")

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
        if self.codebases_dir_override is not None:
            self.codebases_dir_override = (
                self.codebases_dir_override.expanduser().resolve()
            )
        return self

    @cached_property
    def paths(self) -> "Paths":
        return Paths(
            data=self.data_dir,
            config=self.config_dir,
            creds=self.creds_dir,
            codebases_override=self.codebases_dir_override,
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
    codebases_override: Path | None = None

    # ── data/ ─────────────────────────────────────────────────────────────
    @property
    def raw_store_db(self) -> Path:
        return self.data / "raw_store.db"

    @property
    def sessions_db(self) -> Path:
        return self.data / "sessions.db"

    @property
    def research_db(self) -> Path:
        return self.data / "research.db"

    @property
    def chroma(self) -> Path:
        return self.data / "chroma"

    @property
    def notes_dir(self) -> Path:
        return self.data / "notes"

    @property
    def research_output(self) -> Path:
        return self.data / "research_output"

    @property
    def research_context(self) -> Path:
        return self.data / "research_context"

    @property
    def research_streams(self) -> Path:
        return self.data / "research_streams"

    @property
    def codebases(self) -> Path:
        # Honour legacy CODEBASES_DIR env if set; otherwise default under data/.
        return self.codebases_override or (self.data / "codebases")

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
