from fastapi import FastAPI

from .db import lifespan
from .moderation import router
from .moderation.access import Conn

app = FastAPI(
    title="Poetry Moderation API",
    description=(
        "Администратор проверяет решения модераторов, а владелец выбирает, "
        "сколько одобрений нужно для каждого типа заявки."
    ),
    version="1.0.0",
    lifespan=lifespan,
)
app.include_router(router)


@app.get("/health", summary="Проверка соединения с PostgreSQL")
def health(conn: Conn) -> dict[str, str]:
    conn.execute("SELECT 1")
    return {"database": "ok"}
