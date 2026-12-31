from typing import Annotated, Generic, TypeVar
from uuid import UUID

from fastapi import Query
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb
from pydantic import BaseModel

Item = TypeVar("Item")
Limit = Annotated[int, Query(ge=1, le=500)]
Offset = Annotated[int, Query(ge=0, le=2_147_483_647)]


class Page(BaseModel, Generic[Item]):
    total: int
    items: list[Item]


def record_event(conn, *, actor: UUID, event: str, table: str, entity_id: UUID, details: dict):
    """Если запись в журнал не удастся, откатится и само изменение."""
    with conn.cursor(row_factory=dict_row) as cur:
        return cur.execute(
            """
            INSERT INTO action_logs
                (id, user_id, action_type, entity_type, entity_id, details, created_at)
            VALUES (gen_random_uuid(), %s, %s, %s, %s, %s, clock_timestamp())
            RETURNING created_at
            """,
            (actor, event, table, entity_id, Jsonb(details)),
        ).fetchone()["created_at"]
