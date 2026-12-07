"""Apply checked-in PostgreSQL migrations before API startup."""
from os import getenv
from pathlib import Path
import sys
import psycopg

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.config import psycopg_url

database_url = getenv("DATABASE_URL", "")
if not database_url:
    print("DATABASE_URL not set; using in-memory development mode")
else:
    sync_url = psycopg_url(database_url)
    migration_dir = Path(__file__).resolve().parents[1] / "migrations"
    with psycopg.connect(sync_url) as connection:
        connection.execute("SELECT pg_advisory_xact_lock(hashtext('homeops:migrations'))")
        connection.execute("CREATE TABLE IF NOT EXISTS schema_migrations (version varchar(255) PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())")
        for migration in sorted(migration_dir.glob("*.sql")):
            if connection.execute("SELECT 1 FROM schema_migrations WHERE version = %s", (migration.name,)).fetchone():
                print(f"Skipping {migration.name}; already applied")
                continue
            print(f"Applying {migration.name}")
            connection.execute(migration.read_text(encoding="utf-8"))
            connection.execute("INSERT INTO schema_migrations (version) VALUES (%s)", (migration.name,))
        connection.commit()
