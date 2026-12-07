from app.config import psycopg_url, sqlalchemy_sync_url

def test_database_url_conversion_for_native_psycopg():
    async_url = "postgresql+asyncpg://user:password@postgres:5432/homeops"
    assert psycopg_url(async_url) == "postgresql://user:password@postgres:5432/homeops"
    assert sqlalchemy_sync_url(async_url) == "postgresql+psycopg://user:password@postgres:5432/homeops"
    assert sqlalchemy_sync_url("postgresql://user:password@postgres:5432/homeops") == "postgresql+psycopg://user:password@postgres:5432/homeops"
