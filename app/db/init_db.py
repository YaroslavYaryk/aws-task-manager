"""Seed the database with a default superuser on first startup."""

import logging

from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.core.config import settings
from app.schemas.user import UserCreate

log = logging.getLogger(__name__)


async def init_db(db: AsyncSession) -> None:
    existing = await crud.user.get_by_email(db, email=settings.FIRST_SUPERUSER_EMAIL)
    if existing:
        return

    log.info("Creating first superuser: %s", settings.FIRST_SUPERUSER_EMAIL)
    user_in = UserCreate(
        email=settings.FIRST_SUPERUSER_EMAIL,
        username=settings.FIRST_SUPERUSER_USERNAME,
        password=settings.FIRST_SUPERUSER_PASSWORD,
        full_name="Administrator",
    )
    user = await crud.user.create(db, obj_in=user_in)
    await crud.user.set_superuser(db, db_obj=user, value=True)
