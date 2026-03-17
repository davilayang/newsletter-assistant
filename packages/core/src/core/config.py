# src/core/config.py
# Application settings loaded from environment / .env file

from pathlib import Path
from typing import Any

import yaml
from pydantic_settings import BaseSettings, SettingsConfigDict

_CONFIG_DIR = Path(__file__).parents[4] / "config"


def load_model_config() -> dict[str, Any]:
    """Load LLM fallback chain config from config/models.yaml."""
    with (_CONFIG_DIR / "models.yaml").open() as f:
        return yaml.safe_load(f)


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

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

    # Article fetcher
    jina_api_key: str = ""  # optional — higher rate limits on Jina Reader
    rapidapi_key: str = ""  # required for Tier 2 (mediumapi.com)
    tavily_api_key: str = ""  # optional — Tavily Extract for generic URLs

    # Frontend
    storage_secret: str = ""  # signs NiceGUI browser session cookies

    # Phase 2: Neo4j
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""


settings = Settings()
model_config = load_model_config()
