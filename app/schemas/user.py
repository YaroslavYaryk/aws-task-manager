"""
Pydantic v2 schemas for User.

Pattern: separate Create / Update / Read (DB output) schemas.
- Create: fields needed to make a new object (includes password)
- Update: all optional — only supplied fields are changed
- Read:   what we return from the API (never the password hash)
"""

import uuid
from datetime import datetime

from pydantic import BaseModel, EmailStr, Field, field_validator


class UserCreate(BaseModel):
    email: EmailStr
    username: str = Field(min_length=3, max_length=50, pattern=r"^[a-zA-Z0-9_-]+$")
    password: str = Field(min_length=8)
    full_name: str | None = None

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v


class UserUpdate(BaseModel):
    full_name: str | None = None
    email: EmailStr | None = None
    password: str | None = Field(default=None, min_length=8)


class UserRead(BaseModel):
    model_config = {"from_attributes": True}  # replaces orm_mode in Pydantic v2

    id: uuid.UUID
    email: str
    username: str
    full_name: str | None
    is_active: bool
    is_superuser: bool
    created_at: datetime
