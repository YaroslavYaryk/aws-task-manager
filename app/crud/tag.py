from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.models.tag import Tag
from app.schemas.tag import TagCreate, TagRead


class CRUDTag(CRUDBase[Tag, TagCreate, TagRead]):
    async def get_by_name(self, db: AsyncSession, *, name: str) -> Tag | None:
        result = await db.execute(select(Tag).where(Tag.name == name))
        return result.scalar_one_or_none()

    async def get_or_create(self, db: AsyncSession, *, name: str, color: str = "#6366f1") -> Tag:
        existing = await self.get_by_name(db, name=name)
        if existing:
            return existing
        tag = Tag(name=name, color=color)
        db.add(tag)
        await db.commit()
        await db.refresh(tag)
        return tag


tag = CRUDTag(Tag)
