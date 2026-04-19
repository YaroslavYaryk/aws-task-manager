"""
Project CRUD — shows more complex queries:
- Filter by membership (owner OR member)
- selectinload for eager-loading relationships in async context
- Association object manipulation
"""

import uuid

from sqlalchemy import or_, select
from sqlalchemy.orm import selectinload
from sqlalchemy.ext.asyncio import AsyncSession

from app.crud.base import CRUDBase
from app.models.project import Project, ProjectMember, ProjectRole
from app.schemas.project import ProjectCreate, ProjectUpdate


class CRUDProject(CRUDBase[Project, ProjectCreate, ProjectUpdate]):
    def _base_query(self):
        """Eagerly load owner + members.user so we can serialize without lazy I/O."""
        return select(Project).options(
            selectinload(Project.owner),
            selectinload(Project.members).selectinload(ProjectMember.user),
        )

    async def get_with_relations(self, db: AsyncSession, id: uuid.UUID) -> Project | None:
        result = await db.execute(self._base_query().where(Project.id == id))
        return result.scalar_one_or_none()

    async def get_for_user(
        self,
        db: AsyncSession,
        *,
        user_id: uuid.UUID,
        skip: int = 0,
        limit: int = 50,
    ) -> tuple[list[Project], int]:
        """Return projects where user is owner or member, plus total count."""
        # Subquery: project ids where user is a member
        member_subq = select(ProjectMember.project_id).where(
            ProjectMember.user_id == user_id
        )
        base = self._base_query().where(
            or_(Project.owner_id == user_id, Project.id.in_(member_subq))
        )
        total_result = await db.execute(
            select(Project.id).where(
                or_(Project.owner_id == user_id, Project.id.in_(member_subq))
            )
        )
        total = len(total_result.all())
        result = await db.execute(base.offset(skip).limit(limit))
        return list(result.scalars().unique().all()), total

    async def create_with_owner(
        self,
        db: AsyncSession,
        *,
        obj_in: ProjectCreate,
        owner_id: uuid.UUID,
    ) -> Project:
        project = Project(**obj_in.model_dump(), owner_id=owner_id)
        db.add(project)
        await db.flush()  # get the id before committing

        # Add the owner as a member with role OWNER
        membership = ProjectMember(
            project_id=project.id,
            user_id=owner_id,
            role=ProjectRole.OWNER,
        )
        db.add(membership)
        await db.commit()
        return await self.get_with_relations(db, project.id)  # type: ignore[return-value]

    async def add_member(
        self,
        db: AsyncSession,
        *,
        project_id: uuid.UUID,
        user_id: uuid.UUID,
        role: ProjectRole = ProjectRole.MEMBER,
    ) -> ProjectMember:
        membership = ProjectMember(project_id=project_id, user_id=user_id, role=role)
        db.add(membership)
        await db.commit()
        # Re-fetch with user eagerly loaded — needed for response serialization
        result = await db.execute(
            select(ProjectMember)
            .where(ProjectMember.project_id == project_id, ProjectMember.user_id == user_id)
            .options(selectinload(ProjectMember.user))
        )
        return result.scalar_one()

    async def get_membership(
        self, db: AsyncSession, *, project_id: uuid.UUID, user_id: uuid.UUID
    ) -> ProjectMember | None:
        result = await db.execute(
            select(ProjectMember).where(
                ProjectMember.project_id == project_id,
                ProjectMember.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def remove_member(
        self, db: AsyncSession, *, project_id: uuid.UUID, user_id: uuid.UUID
    ) -> bool:
        membership = await self.get_membership(db, project_id=project_id, user_id=user_id)
        if not membership:
            return False
        await db.delete(membership)
        await db.commit()
        return True


project = CRUDProject(Project)
