"""8.1. Администратор проверяет решения модераторов и видит результаты в сводке."""

import os
from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StrictBool, model_validator

from .access import Conn, require_admin
from .common import Limit, Offset, Page, record_event

router = APIRouter(tags=["8.1 · Качество модерации"])
Admin = Annotated[UUID, Depends(require_admin)]


class Quality(BaseModel):
    moderator_id: UUID
    username: str | None
    total_actions: int
    approve_count: int
    reject_count: int
    edit_count: int
    reviewed_count: int
    error_count: int
    quality_percent: float | None = Field(description="Какой процент проверенных решений верен")
    coverage_percent: float | None = Field(description="Какой процент действий уже проверили")


class ReviewInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)

    is_correct: StrictBool
    comment: str | None = Field(default=None, min_length=1, max_length=1000, pattern=r"^[^\x00]*$")

    @model_validator(mode="after")
    def require_reason(self):
        if not self.is_correct and not self.comment:
            raise ValueError("В поле comment объясните, в чём ошибся модератор")
        return self


class Review(BaseModel):
    action_id: UUID
    reviewer_id: UUID
    is_correct: bool
    comment: str | None
    reviewed_at: datetime


class Action(BaseModel):
    action_id: UUID
    task_id: UUID
    moderator_id: UUID
    config_id: UUID
    task_type: str
    task_status: Literal[1, 2, 3, 4]
    entity_id: UUID
    entity_type: str
    action: Literal[1, 2, 3]
    comment: str | None
    created_at: datetime
    review: Review | None


def filters(
    config_id: UUID | None = None,
    since: AwareDatetime | None = None,
    until: AwareDatetime | None = None,
):
    """Учитываем действия с момента since, а саму границу until уже не включаем."""
    if since is not None and until is not None and since >= until:
        raise HTTPException(422, "Параметр since должен быть раньше until")
    return {"config_id": config_id, "since": since, "until": until}


# В журнале остаются все оценки, но в сводку и историю попадает только последняя.
_LATEST = """
    SELECT l.user_id AS reviewer_id, l.created_at AS reviewed_at,
           (l.details->>'is_correct')::boolean AS is_correct, l.details->>'comment' AS comment
    FROM action_logs l
    WHERE l.entity_type = 'moderation_actions' AND l.action_type = 'moderation.review'
      AND l.entity_id = a.id
    ORDER BY l.created_at DESC, l.id DESC
    LIMIT 1
"""
_ACTIONS = f"""
    FROM moderation_actions a
    JOIN moderation_tasks t ON t.id = a.task_id
    JOIN moderation_config c ON c.id = t.config_id
    LEFT JOIN LATERAL ({_LATEST}) r ON true
    WHERE (%(config_id)s::uuid IS NULL OR t.config_id = %(config_id)s)
      AND (%(since)s::timestamptz IS NULL OR a.created_at >= %(since)s)
      AND (%(until)s::timestamptz IS NULL OR a.created_at < %(until)s)
"""
_SUMMARY = f"""
    WITH counts AS (
        SELECT a.moderator_id, count(*) AS total_actions,
               count(*) FILTER (WHERE a.action = 1) AS approve_count,
               count(*) FILTER (WHERE a.action = 2) AS reject_count,
               count(*) FILTER (WHERE a.action = 3) AS edit_count,
               count(r.is_correct) AS reviewed_count,
               count(*) FILTER (WHERE NOT r.is_correct) AS error_count
        {_ACTIONS}
        GROUP BY a.moderator_id
    ), summary AS (
        SELECT u.id AS moderator_id, u.username,
               coalesce(c.total_actions, 0) AS total_actions,
               coalesce(c.approve_count, 0) AS approve_count,
               coalesce(c.reject_count, 0) AS reject_count,
               coalesce(c.edit_count, 0) AS edit_count,
               coalesce(c.reviewed_count, 0) AS reviewed_count,
               coalesce(c.error_count, 0) AS error_count,
               round(100.0 * (c.reviewed_count - c.error_count) /
                     nullif(c.reviewed_count, 0), 2) AS quality_percent,
               round(100.0 * c.reviewed_count / nullif(c.total_actions, 0), 2) AS coverage_percent
        FROM users u JOIN roles role ON role.id = u.role_id
        LEFT JOIN counts c ON c.moderator_id = u.id
        WHERE role.name = %(role)s OR c.moderator_id IS NOT NULL
    )
    SELECT (SELECT count(*) FROM summary) AS total,
           ARRAY(SELECT to_jsonb(s) FROM summary s
                 ORDER BY s.total_actions DESC, s.moderator_id
                 LIMIT %(limit)s OFFSET %(offset)s) AS items
"""
_HISTORY = f"""
    WITH history AS (
        SELECT a.id AS action_id, a.task_id, a.moderator_id, t.config_id, c.task_type,
               t.status AS task_status, t.entity_id, t.entity_type, a.action, a.comment,
               a.created_at,
               CASE WHEN r.reviewed_at IS NOT NULL
                    THEN to_jsonb(r) || jsonb_build_object('action_id', a.id) END AS review
        {_ACTIONS}
          AND a.moderator_id = %(moderator_id)s
          AND (%(reviewed)s::boolean IS NULL OR (r.reviewed_at IS NOT NULL) = %(reviewed)s)
    )
    SELECT (SELECT count(*) FROM history) AS total,
           ARRAY(SELECT to_jsonb(h) FROM history h
                 ORDER BY h.created_at DESC, h.action_id DESC
                 LIMIT %(limit)s OFFSET %(offset)s) AS items
"""


@router.get("/quality", summary="Посмотреть результаты каждого модератора")
def quality(
    conn: Conn,
    admin: Admin,
    selection: Annotated[dict, Depends(filters)],
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[Quality]:
    """В сводку входят действия модератора за выбранный период. Их могли проверить и позже.

    Если за этот период ещё ни одно действие не проверили, `quality_percent` равен `null`.
    """
    params = dict(
        selection, role=os.getenv("MODERATOR_ROLE", "moderator"), limit=limit, offset=offset
    )
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(_SUMMARY, params).fetchone()


@router.get(
    "/moderators/{moderator_id}/actions",
    summary="Посмотреть действия модератора и оценки администратора",
    responses={404: {"description": "Модератор не найден"}},
)
def actions(
    moderator_id: UUID,
    conn: Conn,
    admin: Admin,
    selection: Annotated[dict, Depends(filters)],
    reviewed: bool | None = None,
    limit: Limit = 50,
    offset: Offset = 0,
) -> Page[Action]:
    """Передайте `reviewed=false`, чтобы увидеть, что ещё нужно проверить.

    По полю `action` видно, одобрил модератор заявку (1), отклонил её (2) или внёс правку (3).
    """
    exists = conn.execute(
        """
        SELECT 1 FROM users u JOIN roles role ON role.id = u.role_id
        WHERE u.id = %s AND (role.name = %s OR EXISTS (
            SELECT 1 FROM moderation_actions WHERE moderator_id = u.id
        ))
        """,
        (moderator_id, os.getenv("MODERATOR_ROLE", "moderator")),
    ).fetchone()
    if not exists:
        raise HTTPException(404, "Модератор не найден")
    params = dict(
        selection, moderator_id=moderator_id, reviewed=reviewed, limit=limit, offset=offset
    )
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(_HISTORY, params).fetchone()


@router.put(
    "/actions/{action_id}/review",
    summary="Проверить действие или уточнить оценку",
    responses={404: {"description": "Действие не найдено"}},
)
def review(action_id: UUID, body: ReviewInput, admin: Admin, conn: Conn) -> Review:
    """Если модератор ошибся, передайте `is_correct=false` и объясните причину в `comment`.

    Оценку можно исправить, но решение модератора и статус задачи останутся прежними.
    """
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        target = cur.execute(
            "SELECT moderator_id FROM moderation_actions WHERE id = %s FOR UPDATE",
            (action_id,),
        ).fetchone()
        if not target:
            raise HTTPException(404, "Действие не найдено")
        if target["moderator_id"] == admin:
            raise HTTPException(403, "Нельзя проверять собственное действие")

        previous = cur.execute(
            f"SELECT r.* FROM moderation_actions a CROSS JOIN LATERAL ({_LATEST}) r WHERE a.id = %s",
            (action_id,),
        ).fetchone()
        values = dict(reviewer_id=admin, **body.model_dump())
        if previous and all(previous[key] == value for key, value in values.items()):
            return Review(action_id=action_id, **previous)

        created = record_event(
            conn,
            actor=admin,
            event="moderation.review",
            table="moderation_actions",
            entity_id=action_id,
            details=body.model_dump(),
        )
        return Review(action_id=action_id, reviewed_at=created, **values)
