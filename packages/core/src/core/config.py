# src/core/config.py
# Application settings loaded from environment / .env file

from pydantic_settings import BaseSettings, SettingsConfigDict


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

    # Content fetcher
    youtube_proxy_url: str = (
        ""  # optional — SOCKS proxy for YouTube (cloud IP workaround)
    )
    jina_api_key: str = ""  # optional — higher rate limits on Jina Reader
    rapidapi_key: str = ""  # required for Tier 2 (mediumapi.com)
    tavily_api_key: str = ""  # optional — Tavily Extract for generic URLs

    # Frontend
    storage_secret: str = ""  # signs NiceGUI browser session cookies
    codebases_dir: str = (
        "data/codebases"  # directory containing repos for research panel
    )

    # Phase 2: Neo4j
    neo4j_uri: str = ""
    neo4j_user: str = ""
    neo4j_password: str = ""


settings = Settings()
