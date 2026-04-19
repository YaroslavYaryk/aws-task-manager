import uuid
from datetime import datetime

from pydantic import BaseModel, Field

from app.models.project import ProjectRole
from app.schemas.user import UserRead


class ProjectCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    description: str | None = Field(default=None, max_length=2000)


class ProjectUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    description: str | None = None


class ProjectMemberRead(BaseModel):
    model_config = {"from_attributes": True}

    user: UserRead
    role: ProjectRole
    joined_at: datetime


class ProjectRead(BaseModel):
    model_config = {"from_attributes": True}

    id: uuid.UUID
    name: str
    description: str | None
    owner: UserRead
    created_at: datetime
    updated_at: datetime


class ProjectReadWithMembers(ProjectRead):
    members: list[ProjectMemberRead] = []


class AddMemberRequest(BaseModel):
    user_id: uuid.UUID
    role: ProjectRole = ProjectRole.MEMBER
