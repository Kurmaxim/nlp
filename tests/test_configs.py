import pytest

URL = "/api/v1/moderation/configs"
DICTIONARY = "0cc175b9-c0f1-b6a8-31c3-99e269772661"
POEM = "92eb5ffe-e6ae-2fec-3ad7-1c777531578f"
RHYME = "4a8a08f0-9d37-b737-9564-9038408b5f33"
OWNER = "10000000-0000-0000-0000-000000000005"


def test_config_order_and_pagination(client, owner, db):
    db.execute(
        """
        INSERT INTO moderation_config (task_type, required_approvals_count, priority)
        VALUES ('word', 1, 2), ('archive', 1, NULL)
        """
    )
    response = client.get(URL, headers=owner)
    assert response.status_code == 200
    data = response.json()
    assert data["total"] == 5
    assert [item["task_type"] for item in data["items"]] == [
        "rhyme_disagreement",
        "dictionary_submission",
        "word",
        "poem_submission",
        "archive",
    ]
    assert data["items"][-1]["priority"] is None
    page = client.get(URL, headers=owner, params={"limit": 2, "offset": 1})
    assert page.json() == {"total": 5, "items": data["items"][1:3]}
    empty = client.get(URL, headers=owner, params={"offset": 5})
    assert empty.json() == {"total": 5, "items": []}


def test_patch_changes_only_one_config_and_logs_once(client, owner, db):
    duplicate = "f0000000-0000-0000-0000-000000000001"
    db.execute(
        """
        INSERT INTO moderation_config (id, task_type, required_approvals_count, priority)
        VALUES (%s, 'dictionary_submission', 1, 2)
        """,
        (duplicate,),
    )
    tasks = db.execute("SELECT * FROM moderation_tasks ORDER BY id").fetchall()
    payload = {"required_approvals_count": 3}
    for _ in range(2):
        response = client.patch(f"{URL}/{DICTIONARY}", json=payload, headers=owner)
        assert response.status_code == 200
        assert response.json() == {
            "config_id": DICTIONARY,
            "task_type": "dictionary_submission",
            "priority": 2,
            "required_approvals_count": 3,
        }

    items = client.get(URL, headers=owner).json()["items"]
    assert [(i["config_id"], i["priority"], i["required_approvals_count"]) for i in items] == [
        (RHYME, 3, 1),
        (DICTIONARY, 2, 3),
        (duplicate, 2, 1),
        (POEM, 1, 1),
    ]
    assert db.execute("SELECT * FROM moderation_tasks ORDER BY id").fetchall() == tasks
    events = db.execute(
        "SELECT user_id::text, action_type, entity_type, entity_id::text, details FROM action_logs"
    ).fetchall()
    assert events == [
        (
            OWNER,
            "moderation.threshold",
            "moderation_config",
            DICTIONARY,
            {"old": 2, "new": 3, "task_type": "dictionary_submission"},
        )
    ]


@pytest.mark.parametrize(
    "payload",
    [
        {},
        {"required_approvals_count": 0},
        {"required_approvals_count": -1},
        {"required_approvals_count": "2"},
        {"required_approvals_count": 2.0},
        {"required_approvals_count": True},
        {"required_approvals_count": None},
        {"required_approvals_count": 2, "priority": 9},
    ],
)
def test_invalid_patch_keeps_settings(client, owner, db, payload):
    response = client.patch(f"{URL}/{POEM}", json=payload, headers=owner)
    assert response.status_code == 422
    row = db.execute(
        "SELECT required_approvals_count, priority FROM moderation_config WHERE id = %s",
        (POEM,),
    ).fetchone()
    assert row == (1, 1)
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)


def test_only_available_moderators_count_towards_threshold(client, owner, db):
    db.execute(
        "UPDATE users SET banned_to = now() + interval '1 day' WHERE username = 'moderator_3'"
    )
    response = client.patch(f"{URL}/{POEM}", json={"required_approvals_count": 3}, headers=owner)
    assert response.status_code == 409
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)
    db.execute(
        "UPDATE users SET banned_to = now() - interval '1 day' WHERE username = 'moderator_3'"
    )
    response = client.patch(f"{URL}/{POEM}", json={"required_approvals_count": 3}, headers=owner)
    assert response.status_code == 200
    assert response.json()["required_approvals_count"] == 3


@pytest.mark.parametrize(
    ("config_id", "status"),
    [("00000000-0000-0000-0000-000000000000", 404), ("invalid", 422)],
)
def test_missing_or_invalid_config_id(client, owner, db, config_id, status):
    response = client.patch(
        f"{URL}/{config_id}", json={"required_approvals_count": 2}, headers=owner
    )
    assert response.status_code == status
    assert db.execute("SELECT count(*) FROM action_logs").fetchone() == (0,)
