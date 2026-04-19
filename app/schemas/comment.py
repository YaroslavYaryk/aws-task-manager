import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.schemas.user import UserRead


class CommentCreate(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


class CommentUpdate(BaseModel):
    content: str = Field(min_length=1, max_length=5000)


class CommentRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    content: str
    task_id: uuid.UUID
    author: UserRead
    created_at: datetime
    updated_at: datetime
