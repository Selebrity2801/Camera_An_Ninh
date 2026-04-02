from __future__ import annotations

import os
import sqlite3
from pathlib import Path

import psycopg

BASE_DIR = Path(__file__).resolve().parents[1]
ENV_PATH = BASE_DIR / '.env'
SQLITE_DB_PATH = BASE_DIR / 'surveillance.db'
TABLES = [
    'users',
    'cameras',
    'known_faces',
    'event_logs',
    'password_reset_tokens',
]


def load_env_file(path: Path) -> None:
    if not path.exists():
        return

    for line in path.read_text(encoding='utf-8').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#') or '=' not in stripped:
            continue
        key, value = stripped.split('=', 1)
        os.environ.setdefault(key.strip(), value.strip().strip('"').strip("'"))


load_env_file(ENV_PATH)

postgres_dsn = (
    f"host={os.getenv('POSTGRES_HOST', 'localhost')} "
    f"port={os.getenv('POSTGRES_PORT', '5432')} "
    f"dbname={os.getenv('POSTGRES_DB')} "
    f"user={os.getenv('POSTGRES_USER')} "
    f"password={os.getenv('POSTGRES_PASSWORD')}"
)

if not SQLITE_DB_PATH.exists():
    raise SystemExit(f'SQLite database not found: {SQLITE_DB_PATH}')


def normalize_row(table: str, row: sqlite3.Row) -> tuple:
    data = dict(row)
    if table == 'cameras' and data.get('is_active') is not None:
        data['is_active'] = bool(data['is_active'])
    return tuple(data[column] for column in data.keys())


sqlite_conn = sqlite3.connect(SQLITE_DB_PATH)
sqlite_conn.row_factory = sqlite3.Row
pg_conn = psycopg.connect(postgres_dsn)
pg_conn.autocommit = False

try:
    with pg_conn.cursor() as pg_cur:
        for table in TABLES:
            sqlite_cur = sqlite_conn.execute(f'SELECT * FROM {table} ORDER BY id ASC')
            rows = sqlite_cur.fetchall()
            if not rows:
                print(f'{table}: 0 rows to migrate')
                continue

            columns = rows[0].keys()
            column_list = ', '.join(columns)
            placeholders = ', '.join(['%s'] * len(columns))
            query = (
                f'INSERT INTO {table} ({column_list}) '
                f'VALUES ({placeholders}) '
                f'ON CONFLICT (id) DO NOTHING'
            )
            values = [normalize_row(table, row) for row in rows]
            pg_cur.executemany(query, values)
            print(f'{table}: migrated {len(values)} rows')

        for table in TABLES:
            pg_cur.execute(
                f"SELECT setval(pg_get_serial_sequence('{table}', 'id'), "
                f"COALESCE((SELECT MAX(id) FROM {table}), 1), "
                f"(SELECT MAX(id) IS NOT NULL FROM {table}))"
            )

    pg_conn.commit()
finally:
    sqlite_conn.close()
    pg_conn.close()
