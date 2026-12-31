from concurrent.futures import ThreadPoolExecutor

import pytest

BASE = "/api/v1/moderation"
QUALITY = BASE + "/quality"
MOD = "10000000-0000-0000-0000-000000000001"
ADMIN = "10000000-0000-0000-0000-000000000004"
HISTORY = f"{BASE}/moderators/{MOD}/actions"
WORD = "0cc175b9-c0f1-b6a8-31c3-99e269772661"
ACTION = "30000000-0000-0000-0000-000000000001"
REVIEW = f"{BASE}/actions/{ACTION}/review"


def test_raw_counts_and_empty_sample(client, admin):
    response = client.get(QUALITY, headers=admin)
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 3
    first, second, empty = data["items"]
    assert first == {
        "moderator_id": MOD,
        "username": "moderator_1",
        "total_actions": 4,
        "approve_count": 2,
        "reject_count": 1,
        "edit_count": 1,
        "reviewed_count": 0,
        "error_count": 0,
        "quality_percent": None,
        "coverage_percent": 0.0,
    }
    assert second["total_actions"] == 2
    assert empty["total_actions"] == 0
    assert empty["quality_percent"] is None
    assert empty["coverage_percent"] is None
    assert client.get(QUALITY + "?offset=3", headers=admin).json() == {"total": 3, "items": []}


def test_manual_assessment_and_correction(client, admin, db):
    original = db.execute("SELECT * FROM moderation_actions ORDER BY id").fetchall()
    other = f"{BASE}/actions/30000000-0000-0000-0000-000000000002/review"
    body = {"is_correct": False, "comment": "  Неверный критерий сравнения  "}
    first = client.put(other, json=body, headers=admin)
    assert first.status_code == 200
    assert first.json()["reviewer_id"] == ADMIN
    assert first.json()["comment"] == body["comment"].strip()
    assert first.json() == client.put(other, json=body, headers=admin).json()
    assert client.get(QUALITY, headers=admin).json()["items"][0]["quality_percent"] == 0

    client.put(REVIEW, json={"is_correct": True}, headers=admin).raise_for_status()
    score = client.get(QUALITY, headers=admin).json()["items"][0]
    assert (score["reviewed_count"], score["error_count"]) == (2, 1)
    assert score["quality_percent"] == score["coverage_percent"] == 50
    reviewed = client.get(HISTORY + "?reviewed=true", headers=admin).json()
    assert reviewed["total"] == 2
    assert reviewed["items"][0]["review"] == first.json()
    pending = client.get(HISTORY + "?reviewed=false", headers=admin).json()
    assert pending["total"] == 2
    assert all(r["review"] is None for r in pending["items"])

    corrected = client.put(other, json={"is_correct": True}, headers=admin)
    assert corrected.status_code == 200
    score = client.get(QUALITY, headers=admin).json()["items"][0]
    assert score["quality_percent"] == 100
    assert score["coverage_percent"] == 50
    assert score["error_count"] == 0
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (3,)
    assert db.execute("SELECT * FROM moderation_actions ORDER BY id").fetchall() == original


def test_history_filters_and_half_open_interval(client, admin):
    params = {
        "config_id": WORD,
        "since": "2026-11-01T13:00:00+03:00",
        "until": "2026-11-04T10:00:00Z",
    }
    data = client.get(HISTORY, params=params, headers=admin).json()
    assert data["total"] == 1
    (row,) = data["items"]
    assert row["action_id"] == ACTION and row["task_status"] == 2
    assert row["action"] == 1 and row["task_type"] == "dictionary_submission"
    assert row["review"] is None
    assert row["entity_id"] and "квартал" in row["comment"]
    summary = client.get(QUALITY, params=params, headers=admin).json()
    assert [r["total_actions"] for r in summary["items"]] == [1, 0, 0]
    page = client.get(HISTORY + "?offset=2&limit=1", headers=admin).json()
    assert page["total"] == 4 and page["items"][0]["action"] == 2
    assert client.get(HISTORY + "?offset=4", headers=admin).json() == {"total": 4, "items": []}


def test_self_review_rejected_even_after_promotion(client, admin, db, monkeypatch):
    db.execute(
        "UPDATE users SET role_id=(SELECT id FROM roles WHERE name='admin') WHERE id=%s", (MOD,)
    )
    monkeypatch.setenv("ADMIN_USER_ID", MOD)
    assert client.put(REVIEW, json={"is_correct": True}, headers=admin).status_code == 403
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)
    assert client.get(HISTORY, headers=admin).json()["total"] == 4


@pytest.mark.parametrize(
    "body",
    [
        {"is_correct": False},
        {"is_correct": False, "comment": " "},
        {"is_correct": "false"},
        {"is_correct": 1},
        {"is_correct": True, "reviewer_id": MOD},
        {"is_correct": True, "comment": "x" * 1001},
        {"is_correct": True, "comment": "a\x00b"},
    ],
)
def test_bad_review_cannot_write(client, admin, db, body):
    assert client.put(REVIEW, json=body, headers=admin).status_code == 422
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)


@pytest.mark.parametrize(
    "query",
    [
        "?since=2026-11-01T10:00:00Z&until=2026-11-01T10:00:00Z",
        "?since=2026-11-01T10:00:00",
        "?limit=0",
        "?limit=501",
        "?offset=-1",
        "?config_id=abc",
    ],
)
def test_bad_filters(client, admin, query):
    assert client.get(QUALITY + query, headers=admin).status_code == 422


def test_unknown_ids(client, admin):
    assert client.get(HISTORY.replace(MOD, ADMIN), headers=admin).status_code == 404
    assert (
        client.put(
            REVIEW.replace(ACTION, ADMIN), headers=admin, json={"is_correct": True}
        ).status_code
        == 404
    )
    assert (
        client.put(
            REVIEW.replace(ACTION, "oops"), headers=admin, json={"is_correct": True}
        ).status_code
        == 422
    )


def test_concurrent_review_retries(client, admin, db):
    def send(_):
        return client.put(REVIEW, json={"is_correct": True}, headers=admin)

    with ThreadPoolExecutor(max_workers=4) as pool:
        results = list(pool.map(send, range(4)))
    assert all(r.status_code == 200 and r.json() == results[0].json() for r in results)
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (1,)
