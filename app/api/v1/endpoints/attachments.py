"""
Task attachment endpoints.

Upload flow:
  1. POST /tasks/{task_id}/attachments/upload-url
       → returns a presigned S3 PUT URL (valid 5 min)
  2. Client PUTs file bytes directly to that URL (no FastAPI involved)
  3. POST /tasks/{task_id}/attachments
       → registers the attachment in the DB after upload completes

Download:
  GET /tasks/{task_id}/attachments
       → returns list with short-lived presigned GET URLs (1 hour)

Delete:
  DELETE /attachments/{attachment_id}
       → removes from S3 and DB
"""

import asyncio
import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy.ext.asyncio import AsyncSession

from app import crud
from app.api.deps import get_current_active_user, get_db
from app.models.user import User
from app.schemas.attachment import (
    AttachmentRead,
    AttachmentRegister,
    UploadUrlRequest,
    UploadUrlResponse,
)
from app.services import s3

router = APIRouter(tags=["attachments"])


async def _require_task_membership(db, task_id, user_id):
    task = await crud.task.get_with_relations(db, task_id)
    if not task:
        raise HTTPException(status_code=404, detail="Task not found")
    membership = await crud.project.get_membership(
        db, project_id=task.project_id, user_id=user_id
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")
    return task


@router.post(
    "/tasks/{task_id}/attachments/upload-url",
    response_model=UploadUrlResponse,
)
async def get_upload_url(
    task_id: uuid.UUID,
    body: UploadUrlRequest,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Step 1: get a presigned S3 PUT URL. Client uploads directly to S3."""
    await _require_task_membership(db, task_id, current_user.id)

    s3_key, upload_url = await s3.presigned_upload_url(
        task_id=task_id,
        filename=body.filename,
        content_type=body.content_type,
    )
    return UploadUrlResponse(upload_url=upload_url, s3_key=s3_key)


@router.post(
    "/tasks/{task_id}/attachments",
    response_model=AttachmentRead,
    status_code=status.HTTP_201_CREATED,
)
async def register_attachment(
    task_id: uuid.UUID,
    body: AttachmentRegister,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    """Step 3: after uploading to S3, register the attachment in the database."""
    await _require_task_membership(db, task_id, current_user.id)

    # Verify the object actually landed in S3 before recording it
    exists = await asyncio.to_thread(s3.object_exists, body.s3_key)
    if not exists:
        raise HTTPException(
            status_code=400,
            detail="File not found in S3. Upload it first using the presigned URL.",
        )

    db_attachment = await crud.attachment.create_for_task(
        db, task_id=task_id, uploader_id=current_user.id, obj_in=body
    )
    download_url = await s3.presigned_download_url(db_attachment.s3_key)
    result = AttachmentRead.model_validate(db_attachment)
    result.download_url = download_url
    return result


@router.get("/tasks/{task_id}/attachments", response_model=list[AttachmentRead])
async def list_attachments(
    task_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    await _require_task_membership(db, task_id, current_user.id)

    attachments = await crud.attachment.get_for_task(db, task_id=task_id)

    # Generate download URLs concurrently
    download_urls = await asyncio.gather(
        *[s3.presigned_download_url(a.s3_key) for a in attachments]
    )

    results = []
    for att, url in zip(attachments, download_urls):
        item = AttachmentRead.model_validate(att)
        item.download_url = url
        results.append(item)
    return results


@router.delete("/attachments/{attachment_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_attachment(
    attachment_id: uuid.UUID,
    db: AsyncSession = Depends(get_db),
    current_user: User = Depends(get_current_active_user),
):
    att = await crud.attachment.get(db, id=attachment_id)
    if not att:
        raise HTTPException(status_code=404, detail="Attachment not found")

    # Must be uploader or project admin/owner
    task = await crud.task.get_with_relations(db, att.task_id)
    membership = await crud.project.get_membership(
        db, project_id=task.project_id, user_id=current_user.id
    )
    if not membership:
        raise HTTPException(status_code=403, detail="Not a member of this project")

    from app.models.project import ProjectRole
    if att.uploader_id != current_user.id and membership.role not in (
        ProjectRole.OWNER,
        ProjectRole.ADMIN,
    ):
        raise HTTPException(
            status_code=403, detail="Only the uploader or project admin can delete"
        )

    await s3.delete_object(att.s3_key)
    await crud.attachment.remove(db, id=attachment_id)
