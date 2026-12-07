from functools import lru_cache
from pydantic_settings import BaseSettings, SettingsConfigDict

def psycopg_url(database_url: str) -> str:
    """Convert a SQLAlchemy async URL into a native psycopg connection URL."""
    return database_url.replace("postgresql+asyncpg://", "postgresql://").replace("postgresql+psycopg://", "postgresql://")

def sqlalchemy_sync_url(database_url: str) -> str:
    """Convert the async SQLAlchemy dialect to the synchronous psycopg dialect."""
    if database_url.startswith("postgresql://"):
        return database_url.replace("postgresql://", "postgresql+psycopg://", 1)
    return database_url.replace("+asyncpg", "+psycopg")

class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")
    app_env: str = "development"
    database_url: str = ""
    qdrant_url: str = "http://localhost:6333"
    qdrant_collection: str = "homeops_documents"
    ai_provider: str = "mock"

@lru_cache
def get_settings() -> Settings:
    return Settings()
