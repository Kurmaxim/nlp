"""Для каждого теста создаём отдельную схему PostgreSQL, а после проверки удаляем её."""

import os
from pathlib import Path
from uuid import uuid4

import psycopg
import pytest
from fastapi.testclient import TestClient
from psycopg.conninfo import make_conninfo

from app.main import app

HERE = Path(__file__).parent


@pytest.fixture
def db(monkeypatch):
    url = os.getenv("TEST_DATABASE_URL")
    if not url:
        pytest.fail("Задайте TEST_DATABASE_URL для отдельной тестовой базы PostgreSQL")

    schema = f"test_moderation_{uuid4().hex}"
    dsn = make_conninfo(url, options=f"-c search_path={schema} -c timezone=UTC")
    monkeypatch.setenv("DATABASE_URL", dsn)
    with psycopg.connect(dsn, autocommit=True) as conn:
        conn.execute(f"CREATE SCHEMA {schema}")
        try:
            for name in ("schema.sql", "seed.sql"):
                conn.execute((HERE / name).read_text(encoding="utf-8"))
            yield conn
        finally:
            conn.execute(f"DROP SCHEMA {schema} CASCADE")


@pytest.fixture
def client(db, monkeypatch):
    monkeypatch.setenv("ADMIN_TOKEN", "test-admin")
    monkeypatch.setenv("ADMIN_USER_ID", "10000000-0000-0000-0000-000000000004")
    monkeypatch.setenv("OWNER_TOKEN", "test-owner")
    monkeypatch.setenv("OWNER_USER_ID", "10000000-0000-0000-0000-000000000005")
    for role in ("ADMIN_ROLE", "OWNER_ROLE", "MODERATOR_ROLE"):
        monkeypatch.delenv(role, raising=False)
    with TestClient(app) as session:
        yield session


@pytest.fixture
def admin():
    return {"Authorization": "Bearer test-admin"}


@pytest.fixture
def owner():
    return {"Authorization": "Bearer test-owner"}
