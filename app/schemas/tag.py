from pydantic import BaseModel, Field


class TagCreate(BaseModel):
    name: str = Field(min_length=1, max_length=50)
    color: str = Field(default="#6366f1", pattern=r"^#[0-9a-fA-F]{6}$")


class TagRead(BaseModel):
    model_config = {"from_attributes": True}

    id: int
    name: str
    color: str
