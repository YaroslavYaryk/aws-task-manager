import logging
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_current_active_user, get_db
from app.models.task import TaskPriority, TaskStatus
from app.models.user import User
from app.schemas.common import PaginatedResponse
from app.schemas.task import TaskCreate, TaskRead, TaskUpdate
from app.services import sqs

log = logging.getLogger(__name__)

router = APIRouter(tags=["tasks"])


async def _require_task(db: AsyncSession, task_id: uuid.UUID):
    t = await crud.task.get_with_relations(db, task_id)
    if not t:
        raise HTTPException(status_code=404, detail="Task not found")
    return t


async def _require_project_membership(db, project_id, user_id):
    membership = await crud.project.get_membership(db, project_id=project_id, user_id=user_id)
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")
    return membership


# ── Tasks within a project ───────────────────────────────────────────────────

@router.post(
    "/projects/{project_id}/tasks",
    response_model=TaskRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_task(
    project_id: uuid.UUID,
    task_in: TaskCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    proj = await crud.project.get_with_relations(db, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    await _require_project_membership(db, project_id, current_user.id)

    # Validate assignee is a project member
    if task_in.assignee_id:
        m = await crud.project.get_membership(db, project_id=project_id, user_id=task_in.assignee_id)
        if not m:
            raise HTTPException(status_code=400, detail="Assignee is not a project member")

    return await crud.task.create_for_project(
        db, obj_in=task_in, project_id=project_id, creator_id=current_user.id
    )


@router.get("/projects/{project_id}/tasks", response_model=PaginatedResponse[TaskRead])
async def list_tasks(
    project_id: uuid.UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(20, ge=1, le=100),
    status: TaskStatus | None = None,
    priority: TaskPriority | None = None,
    assignee_id: uuid.UUID | None = None,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    proj = await crud.project.get_with_relations(db, project_id)
    if not proj:
        raise HTTPException(status_code=404, detail="Project not found")
    await _require_project_membership(db, project_id, current_user.id)

    items, total = await crud.task.get_for_project(
        db,
        project_id=project_id,
        skip=skip,
        limit=limit,
        status=status,
        priority=priority,
        assignee_id=assignee_id,
    )
    return PaginatedResponse(items=items, total=total, skip=skip, limit=limit)


# ── Individual task operations ───────────────────────────────────────────────

@router.get("/tasks/{task_id}", response_model=TaskRead)
async def get_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    t = await _require_task(db, task_id)
    await _require_project_membership(db, t.project_id, current_user.id)
    return t


@router.patch("/tasks/{task_id}", response_model=TaskRead)
async def update_task(
    task_id: uuid.UUID,
    task_in: TaskUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    t = await _require_task(db, task_id)
    await _require_project_membership(db, t.project_id, current_user.id)

    if task_in.assignee_id:
        m = await crud.project.get_membership(
            db, project_id=t.project_id, user_id=task_in.assignee_id
        )
        if not m:
            raise HTTPException(status_code=400, detail="Assignee is not a project member")

    previous_assignee_id = t.assignee_id
    updated = await crud.task.update(db, db_obj=t, obj_in=task_in)
    full = await crud.task.get_with_relations(db, updated.id)

    # Publish notification only when assignee actually changes to a new person
    assignee_changed = (
        task_in.assignee_id is not None
        and task_in.assignee_id != previous_assignee_id
    )
    if assignee_changed and full.assignee:
        try:
            await sqs.publish_task_assigned(
                task_id=str(full.id),
                task_title=full.title,
                project_name=full.project.name,
                assignee_email=full.assignee.email,
                assignee_name=full.assignee.full_name or full.assignee.username,
                assigner_name=current_user.full_name or current_user.username,
            )
        except Exception as e:
            # Never fail the API request because of a notification error
            log.error("Failed to publish task.assigned to SQS: %s", e)

    return full


@router.delete("/tasks/{task_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_task(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    t = await _require_task(db, task_id)
    await _require_project_membership(db, t.project_id, current_user.id)
    # Only creator or project admin/owner can delete
    if t.creator_id != current_user.id:
        from app.models.project import ProjectRole
        m = await crud.project.get_membership(db, project_id=t.project_id, user_id=current_user.id)
        if m and m.role not in (ProjectRole.OWNER, ProjectRole.ADMIN):
            raise HTTPException(status_code=403, detail="Only the task creator or project admin can delete")
    await crud.task.remove(db, id=task_id)


# ── Tag management ───────────────────────────────────────────────────────────

@router.post("/tasks/{task_id}/tags/{tag_id}", response_model=TaskRead)
async def add_tag_to_task(
    task_id: uuid.UUID,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    t = await _require_task(db, task_id)
    await _require_project_membership(db, t.project_id, current_user.id)
    result = await crud.task.add_tag(db, task=t, tag_id=tag_id)
    if not result:
        raise HTTPException(status_code=404, detail="Tag not found")
    return result


@router.delete("/tasks/{task_id}/tags/{tag_id}", response_model=TaskRead)
async def remove_tag_from_task(
    task_id: uuid.UUID,
    tag_id: int,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    t = await _require_task(db, task_id)
    await _require_project_membership(db, t.project_id, current_user.id)
    return await crud.task.remove_tag(db, task_id=task_id, tag_id=tag_id)
