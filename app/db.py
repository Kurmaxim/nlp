"""При отдельном запуске API сам открывает пул соединений с PostgreSQL."""

import os
from contextlib import asynccontextmanager

from fastapi import FastAPI, HTTPException, Request
from psycopg import OperationalError
from psycopg.errors import ReadOnlySqlTransaction
from psycopg_pool import ConnectionPool


@asynccontextmanager
async def lifespan(app: FastAPI):
    url = os.getenv("DATABASE_URL")
    if not url:
        app.state.pool = None
        yield
        return

    with ConnectionPool(
        url,
        min_size=0,
        max_size=10,
        timeout=5,
        open=False,
        kwargs={"autocommit": True, "connect_timeout": 4},
    ) as pool:
        app.state.pool = pool
        yield


def db_conn(request: Request):
    pool = request.app.state.pool
    if pool is None:
        raise HTTPException(503, "Не настроено подключение к PostgreSQL")
    try:
        with pool.connection() as conn:
            yield conn
    except ReadOnlySqlTransaction:
        raise HTTPException(
            503, "База открыта только для чтения. Сохранить изменения не удалось."
        ) from None
    except OperationalError:
        raise HTTPException(503, "PostgreSQL недоступен") from None
