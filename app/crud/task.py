"""
Task CRUD — demonstrates:
- Dynamic WHERE clause building (filter by status, priority, assignee)
- selectinload of multiple relationships in one query
- Many-to-many tag management
"""

import uuid

from sqlalchemy import select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.models.tag import Tag
from app.models.task import Task, TaskPriority, TaskStatus
from app.schemas.task import TaskCreate, TaskUpdate


class CRUDTask(CRUDBase[Task, TaskCreate, TaskUpdate]):
    def _base_query(self):
        return select(Task).options(
            selectinload(Task.creator),
            selectinload(Task.assignee),
            selectinload(Task.tags),
            selectinload(Task.project),
        )

    async def get_with_relations(self, db: AsyncSession, id: uuid.UUID) -> Task | None:
        result = await db.execute(self._base_query().where(Task.id == id))
        return result.scalar_one_or_none()

    async def get_for_project(
        self,
        db: AsyncSession,
        *,
        project_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
        status: TaskStatus | None = None,
        priority: TaskPriority | None = None,
        assignee_id: uuid.UUID | None = None,
    ) -> tuple[list[Task], int]:
        filters = [Task.project_id == project_id]
        if status:
            filters.append(Task.status == status)
        if priority:
            filters.append(Task.priority == priority)
        if assignee_id:
            filters.append(Task.assignee_id == assignee_id)

        count_result = await db.execute(
            select(Task.id).where(*filters)
        )
        total = len(count_result.all())

        result = await db.execute(
            self._base_query().where(*filters).offset(skip).limit(limit)
        )
        return list(result.scalars().unique().all()), total

    async def create_for_project(
        self,
        db: AsyncSession,
        *,
        obj_in: TaskCreate,
        project_id: uuid.UUID,
        creator_id: uuid.UUID,
    ) -> Task:
        task = Task(
            **obj_in.model_dump(exclude={"assignee_id"}),
            project_id=project_id,
            creator_id=creator_id,
            assignee_id=obj_in.assignee_id,
        )
        db.add(task)
        await db.commit()
        return await self.get_with_relations(db, task.id)  # type: ignore[return-value]

    async def add_tag(
        self, db: AsyncSession, *, task: Task, tag_id: int
    ) -> Task | None:
        tag_result = await db.execute(select(Tag).where(Tag.id == tag_id))
        tag = tag_result.scalar_one_or_none()
        if not tag:
            return None
        # Eagerly load tags collection so we can append
        full_task = await self.get_with_relations(db, task.id)
        if full_task and tag not in full_task.tags:
            full_task.tags.append(tag)
            await db.commit()
        return await self.get_with_relations(db, task.id)

    async def remove_tag(
        self, db: AsyncSession, *, task_id: uuid.UUID, tag_id: int
    ) -> Task | None:
        full_task = await self.get_with_relations(db, task_id)
        if not full_task:
            return None
        full_task.tags = [t for t in full_task.tags if t.id != tag_id]
        await db.commit()
        return await self.get_with_relations(db, task_id)


task = CRUDTask(Task)
