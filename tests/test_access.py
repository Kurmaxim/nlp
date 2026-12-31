from concurrent.futures import ThreadPoolExecutor

import psycopg
import pytest
from fastapi.testclient import TestClient

from app.main import app

QUALITY = "/api/v1/moderation/quality"
CONFIGS = "/api/v1/moderation/configs"
POEM = CONFIGS + "/92eb5ffe-e6ae-2fec-3ad7-1c777531578f"
UPDATE = {"required_approvals_count": 2}


def test_no_database_config(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    with TestClient(app) as session:
        assert session.get("/health").status_code == 503
        assert session.get("/docs").status_code == 200
        assert POEM.rsplit("/", 1)[0] in session.get("/openapi.json").json()["paths"]


def test_access_and_role_separation(client, admin, owner, db):
    assert client.get("/health").json() == {"database": "ok"}
    assert client.get(QUALITY).status_code == 401
    assert client.get(CONFIGS).headers["www-authenticate"] == "Bearer"
    assert client.get(QUALITY, headers=owner).status_code == 403
    assert client.get(CONFIGS, headers=admin).status_code == 403
    assert client.patch(POEM, headers=admin, json=UPDATE).status_code == 403
    assert client.get(QUALITY, headers={"Authorization": "Bearer wrong"}).status_code == 403
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)


def test_current_role_and_ban_checked_per_request(client, admin, db):
    assert client.get(QUALITY, headers=admin).status_code == 200
    db.execute("UPDATE users SET banned_to = now() + interval '1 day' WHERE username='admin'")
    assert client.get(QUALITY, headers=admin).status_code == 403
    db.execute(
        "UPDATE users SET banned_to = NULL, role_id=(SELECT id FROM roles WHERE name='moderator') "
        "WHERE username='admin'"
    )
    assert client.get(QUALITY, headers=admin).status_code == 403


def test_invalid_auth_setup_fails_closed(client, admin, monkeypatch):
    monkeypatch.setenv("ADMIN_USER_ID", "bad-uuid")
    assert client.get(QUALITY, headers=admin).status_code == 503
    monkeypatch.setenv("ADMIN_USER_ID", "10000000-0000-0000-0000-000000000004")
    monkeypatch.setenv("OWNER_TOKEN", "test-admin")
    assert client.get(QUALITY, headers=admin).status_code == 503


def test_audit_error_rolls_back_change(client, owner, db):
    db.execute("ALTER TABLE action_logs ADD CONSTRAINT fail_test CHECK (false)")
    with pytest.raises(psycopg.errors.CheckViolation):
        client.patch(POEM, json=UPDATE, headers=owner)
    result = client.get(CONFIGS, headers=owner).json()
    assert result["items"][-1]["required_approvals_count"] == 1
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)


def test_concurrent_patch_retries(client, owner, db):
    def change(_):
        return client.patch(POEM, headers=owner, json=UPDATE)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(change, range(4)))
    assert all(r.status_code == 200 and r.json()["required_approvals_count"] == 2 for r in results)
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (1,)


def test_read_only_pool_cannot_change_configuration(client, owner, db):
    with app.state.pool.connection() as conn:
        conn.execute("SET default_transaction_read_only = on")
    response = client.patch(POEM, headers=owner, json=UPDATE)
    assert response.status_code == 503
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)


def test_pool_timeout_is_sanitized(client, monkeypatch):
    def unavailable():
        raise psycopg.OperationalError("sensitive connection details")

    monkeypatch.setattr(app.state.pool, "connection", unavailable)
    response = client.get("/health")
    assert response.status_code == 503
    assert "sensitive" not in response.text
