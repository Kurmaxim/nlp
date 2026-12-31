from fastapi import APIRouter

from . import configs, quality

router = APIRouter(
    prefix="/api/v1/moderation",
    responses={
        401: {"description": "Нужен Bearer-токен"},
        403: {"description": "Неверный токен, недостаточно прав или действует блокировка"},
        503: {"description": "Не настроен доступ или недоступна база данных"},
    },
)
router.include_router(quality.router)
router.include_router(configs.router)
