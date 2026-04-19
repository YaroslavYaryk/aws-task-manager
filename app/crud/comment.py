import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.models.comment import Comment
from app.schemas.comment import CommentCreate, CommentUpdate


class CRUDComment(CRUDBase[Comment, CommentCreate, CommentUpdate]):
    def _base_query(self):
        return select(Comment).options(selectinload(Comment.author))

    async def get_with_author(self, db: AsyncSession, id: uuid.UUID) -> Comment | None:
        result = await db.execute(self._base_query().where(Comment.id == id))
        return result.scalar_one_or_none()

    async def get_for_task(
        self, db: AsyncSession, *, task_id: uuid.UUID, skip: int = 0, limit: int = 50
    ) -> tuple[list[Comment], int]:
        count_result = await db.execute(
            select(Comment.id).where(Comment.task_id == task_id)
        )
        total = len(count_result.all())
        result = await db.execute(
            self._base_query()
            .where(Comment.task_id == task_id)
            .order_by(Comment.created_at)
            .offset(skip)
            .limit(limit)
        )
        return list(result.scalars().all()), total

    async def create_for_task(
        self,
        db: AsyncSession,
        *,
        obj_in: CommentCreate,
        task_id: uuid.UUID,
        author_id: uuid.UUID,
    ) -> Comment:
        comment = Comment(
            content=obj_in.content,
            task_id=task_id,
            author_id=author_id,
        )
        db.add(comment)
        await db.commit()
        return await self.get_with_author(db, comment.id)  # type: ignore[return-value]


comment = CRUDComment(Comment)
