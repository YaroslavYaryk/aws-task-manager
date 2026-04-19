import uuid
from datetime import datetime

from pydantic import BaseModel, Field


class UploadUrlRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=128)
    size_bytes: int | None = Field(default=None, gt=0, le=100 * 1024 * 1024)  # 100 MB max


class UploadUrlResponse(BaseModel):
    upload_url: str
    s3_key: str
    expires_in: int = 300


class AttachmentRegister(BaseModel):
    s3_key: str = Field(min_length=1, max_length=1024)
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=128)
    size_bytes: int | None = Field(default=None, gt=0)


class AttachmentRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    task_id: uuid.UUID
    filename: str
    content_type: str
    size_bytes: int | None
    uploader_id: uuid.UUID
    created_at: datetime
    download_url: str | None = None  # populated by endpoint, not stored in DB
