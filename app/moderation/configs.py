"""8.2. Владелец выбирает, сколько модераторов должны одобрить заявку каждого типа."""

import os
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from psycopg.rows import dict_row
from pydantic import BaseModel, ConfigDict, Field

from .access import Conn, require_owner
from .common import Limit, Offset, Page, record_event

router = APIRouter(tags=["8.2 · Число одобрений"])
Owner = Annotated[UUID, Depends(require_owner)]


class Config(BaseModel):
    config_id: UUID
    task_type: str
    priority: int | None
    required_approvals_count: int


class Threshold(BaseModel):
    model_config = ConfigDict(extra="forbid")
    required_approvals_count: int = Field(strict=True, ge=1, le=2_147_483_647, examples=[2])


@router.get("/configs", summary="Посмотреть, сколько одобрений нужно для каждого типа заявки")
def configs(conn: Conn, owner: Owner, limit: Limit = 50, offset: Offset = 0) -> Page[Config]:
    """В списке есть и те типы заявок, по которым пока нет открытых задач.

    Порядок и `config_id` те же, что и в задаче 8.4.
    """
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            SELECT (SELECT count(*) FROM moderation_config) AS total,
                   ARRAY(SELECT to_jsonb(p) FROM (
                       SELECT id AS config_id, task_type, priority, required_approvals_count
                       FROM moderation_config
                       ORDER BY priority DESC NULLS LAST, task_type, id
                       LIMIT %s OFFSET %s
                   ) p) AS items
            """,
            (limit, offset),
        ).fetchone()


@router.patch(
    "/configs/{config_id}",
    summary="Изменить число одобрений",
    responses={
        404: {"description": "Конфигурация не найдена"},
        409: {"description": "Для такого числа одобрений не хватает модераторов"},
    },
)
def update_config(config_id: UUID, body: Threshold, owner: Owner, conn: Conn) -> Config:
    """Укажите, сколько одобрений нужно для выбранного типа заявки.

    Приоритет, уже отданные голоса и статусы задач останутся прежними.
    """
    count = body.required_approvals_count
    with conn.transaction(), conn.cursor(row_factory=dict_row) as cur:
        row = cur.execute(
            """
            SELECT id AS config_id, task_type, priority, required_approvals_count
            FROM moderation_config WHERE id = %s FOR UPDATE
            """,
            (config_id,),
        ).fetchone()
        if row is None:
            raise HTTPException(404, "Конфигурация не найдена")
        old = row["required_approvals_count"]
        if count == old:
            return Config(**row)

        available = cur.execute(
            """
            SELECT count(*) AS n FROM users u JOIN roles r ON r.id = u.role_id
            WHERE r.name = %s AND (u.banned_to IS NULL OR u.banned_to <= now())
            """,
            (os.getenv("MODERATOR_ROLE", "moderator"),),
        ).fetchone()["n"]
        if count > available:
            raise HTTPException(
                409, f"Не хватает модераторов. Сейчас их {available}, а нужно {count}."
            )

        updated = cur.execute(
            """
            UPDATE moderation_config SET required_approvals_count = %s WHERE id = %s
            RETURNING id AS config_id, task_type, priority, required_approvals_count
            """,
            (count, config_id),
        ).fetchone()
        record_event(
            conn,
            actor=owner,
            event="moderation.threshold",
            table="moderation_config",
            entity_id=config_id,
            details={"task_type": row["task_type"], "old": old, "new": count},
        )
        return Config(**updated)
