"""
Project endpoints — demonstrates:
- Ownership/membership authorization in route handlers
- Using PaginatedResponse wrapper
- Injecting the current user into CRUD calls
- Redis caching for the project list (30-second TTL, invalidated on mutations)
"""

import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_current_active_user, get_db
from app.models.project import ProjectRole
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.project import (
    AddMemberRequest,
    ProjectCreate,
    ProjectMemberRead,
    ProjectRead,
    ProjectReadWithMembers,
    ProjectUpdate,
)
from app.services import redis_client

router = APIRouter(prefix="/projects", tags=["projects"])


def _list_cache_key(user_id: uuid.UUID, skip: int, limit: int) -> str:
    return f"cache:projects:{user_id}:{skip}:{limit}"


def _user_cache_pattern(user_id: uuid.UUID) -> str:
    return f"cache:projects:{user_id}:*"


async def _require_project(db: AsyncSession, project_id: uuid.UUID) -> object:
    proj = await crud.project.get_with_relations(db, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    return proj


async def _require_membership(db, project_id, user_id, min_role: ProjectRole | None = None):
    membership = await crud.project.get_membership(db, project_id=project_id, user_id=user_id)
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")
    if min_role == ProjectRole.OWNER and membership.role != ProjectRole.OWNER:
        raise HTTPException(status_code=403, detail="Only the project owner can do this")
    if min_role == ProjectRole.ADMIN and membership.role not in (ProjectRole.OWNER, ProjectRole.ADMIN):
        raise HTTPException(status_code=403, detail="Admin or owner role required")
    return membership


@router.post("/", response_model=ProjectReadWithMembers, status_code=status.HTTP_201_CREATED)
async def create_project(
    project_in: ProjectCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    project = await crud.project.create_with_owner(db, obj_in=project_in, owner_id=current_user.id)
    await redis_client.cache_invalidate(_user_cache_pattern(current_user.id))
    return project


@router.get("/", response_model=PaginatedResponse[ProjectRead])
async def list_projects(
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    cache_key = _list_cache_key(current_user.id, skip, limit)
    cached = await redis_client.cache_get(cache_key)
    if cached is not None:
        return cached

    items, total = await crud.project.get_for_user(
        db, user_id=current_user.id, skip=skip, limit=limit
    )
    result = PaginatedResponse(items=items, total=total, skip=skip, limit=limit)
    await redis_client.cache_set(cache_key, result.model_dump())
    return result


@router.get("/{project_id}", response_model=ProjectReadWithMembers)
async def get_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    proj = await _require_project(db, project_id)
    await _require_membership(db, project_id, current_user.id)
    return proj


@router.patch("/{project_id}", response_model=ProjectReadWithMembers)
async def update_project(
    project_id: uuid.UUID,
    project_in: ProjectUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    proj = await _require_project(db, project_id)
    await _require_membership(db, project_id, current_user.id, min_role=ProjectRole.ADMIN)
    updated = await crud.project.update(db, db_obj=proj, obj_in=project_in)
    await redis_client.cache_invalidate(_user_cache_pattern(current_user.id))
    return await crud.project.get_with_relations(db, updated.id)


@router.delete("/{project_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_project(
    project_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    await _require_project(db, project_id)
    await _require_membership(db, project_id, current_user.id, min_role=ProjectRole.OWNER)
    await crud.project.remove(db, id=project_id)
    await redis_client.cache_invalidate(_user_cache_pattern(current_user.id))


@router.post("/{project_id}/members", response_model=ProjectMemberRead, status_code=status.HTTP_201_CREATED)
async def add_member(
    project_id: uuid.UUID,
    body: AddMemberRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    await _require_project(db, project_id)
    await _require_membership(db, project_id, current_user.id, min_role=ProjectRole.ADMIN)

    new_user = await crud.user.get(db, id=body.user_id)
    if not new_user:
        raise HTTPException(status_code=404, detail="User not found")

    existing = await crud.project.get_membership(db, project_id=project_id, user_id=body.user_id)
    if existing:
        raise HTTPException(status_code=409, detail="User is already a member")

    return await crud.project.add_member(db, project_id=project_id, user_id=body.user_id, role=body.role)


@router.delete("/{project_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_member(
    project_id: uuid.UUID,
    user_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    await _require_project(db, project_id)
    await _require_membership(db, project_id, current_user.id, min_role=ProjectRole.ADMIN)

    membership = await crud.project.get_membership(db, project_id=project_id, user_id=user_id)
    if not membership:
        raise HTTPException(status_code=404, detail="Member not found")
    if membership.role == ProjectRole.OWNER:
        raise HTTPException(status_code=400, detail="Cannot remove the project owner")

    await crud.project.remove_member(db, project_id=project_id, user_id=user_id)
