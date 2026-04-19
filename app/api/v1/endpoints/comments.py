import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_current_active_user, get_db
from app.models.user import User
from app.schemas.comment import CommentCreate, CommentRead, CommentUpdate
from app.schemas.common import PaginatedResponse

router = APIRouter(tags=["comments"])


@router.post(
    "/tasks/{task_id}/comments",
    response_model=CommentRead,
    status_code=status.HTTP_201_CREATED,
)
async def create_comment(
    task_id: uuid.UUID,
    comment_in: CommentCreate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    task = await crud.task.get_with_relations(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    membership = await crud.project.get_membership(
        db, project_id=task.project_id, user_id=current_user.id
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")

    return await crud.comment.create_for_task(
        db, obj_in=comment_in, task_id=task_id, author_id=current_user.id
    )


@router.get("/tasks/{task_id}/comments", response_model=PaginatedResponse[CommentRead])
async def list_comments(
    task_id: uuid.UUID,
    skip: int = Query(0, ge=0),
    limit: int = Query(50, ge=1, le=200),
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    task = await crud.task.get_with_relations(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    membership = await crud.project.get_membership(
        db, project_id=task.project_id, user_id=current_user.id
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")

    items, total = await crud.comment.get_for_task(db, task_id=task_id, skip=skip, limit=limit)
    return PaginatedResponse(items=items, total=total, skip=skip, limit=limit)


@router.patch("/comments/{comment_id}", response_model=CommentRead)
async def update_comment(
    comment_id: uuid.UUID,
    comment_in: CommentUpdate,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    c = await crud.comment.get_with_author(db, comment_id)
    if not c:
        raise HTTPException(status_code=404, detail="Comment not found")
    if c.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Can only edit your own comments")
    return await crud.comment.update(db, db_obj=c, obj_in=comment_in)


@router.delete("/comments/{comment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_comment(
    comment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    c = await crud.comment.get_with_author(db, comment_id)
    if not c:
        raise HTTPException(status_code=404, detail="Comment not found")
    if c.author_id != current_user.id:
        raise HTTPException(status_code=403, detail="Can only delete your own comments")
    await crud.comment.remove(db, id=comment_id)
