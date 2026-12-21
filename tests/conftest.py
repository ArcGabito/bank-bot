"""Fixtures compartidas.

Las pruebas de integración usan un SQL Server real: cada sesión de pytest crea su
propia base `bankbot_test_<aleatorio>` y la borra al terminar. La conexión se lee de
BANKBOT_TEST_DB_CONNECTION_STRING (ODBC o formato SSMS) o de
BANKBOT_TEST_DB_SERVER/_PORT/_USER/_PASSWORD/_TRUST_CERT, del entorno o de .env.test.
Sin conexión, esas pruebas se omiten (o fallan con BANKBOT_TEST_DB_REQUIRED=true).
"""

from __future__ import annotations

import os
import secrets
from collections.abc import Iterator
from pathlib import Path

import pytest
from dotenv import dotenv_values

from bankbot.config import Config, load_config
from bankbot.infrastructure.db.admin import create_empty_database, drop_database
from bankbot.infrastructure.db.connection import Database
from bankbot.infrastructure.db.migration import run_migrations

ROOT = Path(__file__).resolve().parents[1]
_TABLES: tuple[str, ...] = (
    "webhook_deliveries",
    "outbox_events",
    "webhooks",
    "jobs",
    "schedules",
    "audit_log",
    "match_items",
    "matches",
    "open_items",
    "bank_transactions",
    "statements",
    "review_sessions",
    "api_keys",
    "users",
    "bot_runs",
)


def _test_env() -> dict[str, str]:
    values: dict[str, str] = {}
    env_file = ROOT / ".env.test"
    if env_file.is_file():
        values.update({k: v for k, v in dotenv_values(env_file).items() if v is not None})
    values.update({k: v for k, v in os.environ.items() if k.startswith("BANKBOT_TEST_")})
    return values


def _db_env(test: dict[str, str], name: str) -> dict[str, str] | None:
    env: dict[str, str] = {"BANKBOT_DB_NAME": name}
    if test.get("BANKBOT_TEST_DB_CONNECTION_STRING"):
        env["BANKBOT_DB_CONNECTION_STRING"] = test["BANKBOT_TEST_DB_CONNECTION_STRING"]
        return env
    if not test.get("BANKBOT_TEST_DB_SERVER"):
        return None
    env["BANKBOT_DB_SERVER"] = test["BANKBOT_TEST_DB_SERVER"]
    if test.get("BANKBOT_TEST_DB_PORT"):
        env["BANKBOT_DB_PORT"] = test["BANKBOT_TEST_DB_PORT"]
    if test.get("BANKBOT_TEST_DB_USER"):
        env["BANKBOT_DB_AUTH"] = "sql"
        env["BANKBOT_DB_USER"] = test["BANKBOT_TEST_DB_USER"]
        env["BANKBOT_DB_PASSWORD"] = test.get("BANKBOT_TEST_DB_PASSWORD", "")
    else:
        env["BANKBOT_DB_AUTH"] = "windows"
    env["BANKBOT_DB_TRUST_CERT"] = test.get("BANKBOT_TEST_DB_TRUST_CERT", "false")
    return env


def make_config(
    tmp_path: Path, extra: dict[str, str] | None = None, db_env: dict[str, str] | None = None
) -> Config:
    env = {
        "BANKBOT_DATA_DIR": str(tmp_path / "data"),
        "BANKBOT_EXPORT_DIR": str(tmp_path / "exports"),
        "BANKBOT_INBOX_DIR": str(tmp_path / "inbox"),
        "BANKBOT_LOG_LEVEL": "warning",
        **(db_env or {}),
        **(extra or {}),
    }
    return load_config(env, cwd=tmp_path)


@pytest.fixture(scope="session")
def db_env() -> Iterator[dict[str, str]]:
    test = _test_env()
    name = f"bankbot_test_{secrets.token_hex(4)}"
    env = _db_env(test, name)
    if env is None:
        if (
            test.get("BANKBOT_TEST_DB_REQUIRED", os.environ.get("BANKBOT_TEST_DB_REQUIRED"))
            == "true"
        ):
            pytest.fail("Falta la conexión de pruebas (BANKBOT_TEST_DB_*)")
        pytest.skip("Sin SQL Server de pruebas: define BANKBOT_TEST_DB_* o .env.test")
    config = load_config(env)
    master = Database.from_config(config.db, config.env, database="master", pooled=False)
    create_empty_database(master, name, replace=True)
    database = Database.from_config(config.db, config.env)
    run_migrations(database)
    database.dispose()
    yield env
    drop_database(master, name)
    master.dispose()


@pytest.fixture(scope="session")
def database(db_env: dict[str, str]) -> Iterator[Database]:
    config = load_config(db_env)
    db = Database.from_config(config.db, config.env)
    yield db
    db.dispose()


@pytest.fixture
def clean_db(database: Database) -> Database:
    with database.begin() as conn:
        for table in _TABLES:
            conn.exec_driver_sql(f"DELETE FROM {table}")
    return database


@pytest.fixture
def config(tmp_path: Path, db_env: dict[str, str]) -> Config:
    return make_config(tmp_path, db_env=db_env)
