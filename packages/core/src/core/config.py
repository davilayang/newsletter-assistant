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

    # LLM fallback chain
    llm_primary_model: str = "nemotron-3-super"
    llm_primary_base_url: str = "https://ollama.com/v1"
    llm_groq_model: str = "llama-3.3-70b-versatile"
    llm_fallback_model: str = "gpt-4.1-mini"
    llm_fallback_base_url: str = ""
    llm_fallback_timeout: float = 10.0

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
