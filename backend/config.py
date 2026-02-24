import os
from pydantic_settings import BaseSettings, SettingsConfigDict

BASE_DIR = os.path.dirname(os.path.dirname(__file__))

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    GROQ_API_KEY: str = ""
    REDIS_URL: str | None = None
    HIGH_TRAFFIC: bool = False

    # SQLite by default (no subscription required)
    DATABASE_URL: str = "sqlite:///./backend/data/app.db"

    # CORS
    CORS_ALLOW_ORIGINS: str = "*"  # comma-separated or '*'

    # LLM
    LLM_TEMPERATURE: float = 0.7
    LLM_MAX_TOKENS: int = 700
    LLM_TOP_P: float = 0.9
    LLM_MAX_TOOL_STEPS: int = 6

    # Uploads
    UPLOAD_DIR: str = "./backend/data/uploads"

settings = Settings()

def cors_origins_list() -> list[str]:
    raw = (settings.CORS_ALLOW_ORIGINS or "*").strip()
    if raw == "*":
        return ["*"]
    return [x.strip() for x in raw.split(",") if x.strip()]
