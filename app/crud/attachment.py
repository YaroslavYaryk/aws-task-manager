import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.models.attachment import TaskAttachment
from app.schemas.attachment import AttachmentRegister


class CRUDAttachment(CRUDBase[TaskAttachment, AttachmentRegister, AttachmentRegister]):
    async def create_for_task(
        self,
        db: AsyncSession,
        *,
        task_id: uuid.UUID,
        uploader_id: uuid.UUID,
        obj_in: AttachmentRegister,
    ) -> TaskAttachment:
        attachment = TaskAttachment(
            task_id=task_id,
            uploader_id=uploader_id,
            **obj_in.model_dump(),
        )
        db.add(attachment)
        await db.commit()
        await db.refresh(attachment)
        return attachment

    async def get_for_task(
        self, db: AsyncSession, *, task_id: uuid.UUID
    ) -> list[TaskAttachment]:
        result = await db.execute(
            select(TaskAttachment)
            .where(TaskAttachment.task_id == task_id)
            .order_by(TaskAttachment.created_at.desc())
        )
        return list(result.scalars().all())


attachment = CRUDAttachment(TaskAttachment)
