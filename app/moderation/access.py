"""Токен определяет пользователя, а его роль и блокировку проверяем в базе при каждом запросе."""

import os
from secrets import compare_digest
from typing import Annotated
from uuid import UUID

from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from psycopg import Connection

from ..db import db_conn

Conn = Annotated[Connection, Depends(db_conn)]
Credentials = Annotated[HTTPAuthorizationCredentials | None, Depends(HTTPBearer(auto_error=False))]


def _check(conn: Connection, credentials: HTTPAuthorizationCredentials | None, role: str) -> UUID:
    if credentials is None:
        raise HTTPException(401, "Нужен Bearer-токен", headers={"WWW-Authenticate": "Bearer"})

    prefix = role.upper()
    token = os.getenv(f"{prefix}_TOKEN")
    if not token or os.getenv("ADMIN_TOKEN") == os.getenv("OWNER_TOKEN"):
        raise HTTPException(503, "Настройте разные токены администратора и владельца")
    if not compare_digest(credentials.credentials.encode(), token.encode()):
        raise HTTPException(403, "Доступ запрещён")

    try:
        user_id = UUID(os.getenv(f"{prefix}_USER_ID", ""))
    except ValueError:
        raise HTTPException(503, f"Не настроен {prefix}_USER_ID") from None

    allowed = conn.execute(
        """
        SELECT 1 FROM users u JOIN roles r ON r.id = u.role_id
        WHERE u.id = %s AND r.name = %s
          AND (u.banned_to IS NULL OR u.banned_to <= now())
        """,
        (user_id, os.getenv(f"{prefix}_ROLE", role)),
    ).fetchone()
    if not allowed:
        raise HTTPException(403, "Доступ запрещён")
    return user_id


def require_admin(credentials: Credentials, conn: Conn) -> UUID:
    return _check(conn, credentials, "admin")


def require_owner(credentials: Credentials, conn: Conn) -> UUID:
    return _check(conn, credentials, "owner")
