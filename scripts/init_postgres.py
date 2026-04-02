from __future__ import annotations

import os
from pathlib import Path
from urllib.parse import quote_plus

import psycopg
from psycopg import sql


BASE_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = BASE_DIR / ".env"


def load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith("#") or "=" not in stripped:
            continue

        key, value = stripped.split("=", 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


def get_required_env(name: str) -> str:
    value = os.getenv(name, "").strip()
    if not value:
        raise SystemExit(f"Missing required environment value: {name}")
    return value


def main() -> None:
    load_env_file(ENV_PATH)

    host = os.getenv("POSTGRES_HOST", "localhost").strip() or "localhost"
    port = int(os.getenv("POSTGRES_PORT", "5432").strip() or "5432")
    admin_user = os.getenv("POSTGRES_ADMIN_USER", "postgres").strip() or "postgres"
    admin_password = get_required_env("POSTGRES_ADMIN_PASSWORD")
    admin_db = os.getenv("POSTGRES_ADMIN_DB", "postgres").strip() or "postgres"

    app_db = get_required_env("POSTGRES_DB")
    app_user = get_required_env("POSTGRES_USER")
    app_password = get_required_env("POSTGRES_PASSWORD")

    with psycopg.connect(
        host=host,
        port=port,
        dbname=admin_db,
        user=admin_user,
        password=admin_password,
        autocommit=True,
    ) as connection:
        with connection.cursor() as cursor:
            cursor.execute("SELECT 1 FROM pg_roles WHERE rolname = %s", (app_user,))
            if cursor.fetchone() is None:
                cursor.execute(
                    sql.SQL("CREATE ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(app_user),
                        sql.Literal(app_password),
                    )
                )
                print(f"Created role: {app_user}")
            else:
                cursor.execute(
                    sql.SQL("ALTER ROLE {} WITH LOGIN PASSWORD {}").format(
                        sql.Identifier(app_user),
                        sql.Literal(app_password),
                    )
                )
                print(f"Updated password for role: {app_user}")

            cursor.execute("SELECT 1 FROM pg_database WHERE datname = %s", (app_db,))
            if cursor.fetchone() is None:
                cursor.execute(
                    sql.SQL("CREATE DATABASE {} OWNER {}").format(
                        sql.Identifier(app_db),
                        sql.Identifier(app_user),
                    )
                )
                print(f"Created database: {app_db}")
            else:
                print(f"Database already exists: {app_db}")

            cursor.execute(
                sql.SQL("GRANT ALL PRIVILEGES ON DATABASE {} TO {}").format(
                    sql.Identifier(app_db),
                    sql.Identifier(app_user),
                )
            )

    database_url = (
        f"postgresql+psycopg://{quote_plus(app_user)}:{quote_plus(app_password)}"
        f"@{host}:{port}/{quote_plus(app_db)}"
    )
    print("PostgreSQL is ready for SecureVision.")
    print(f"DATABASE_URL={database_url}")


if __name__ == "__main__":
    main()
