"""
Shared schema utilities.

PaginatedResponse is a generic wrapper used across all list endpoints.
Generic schemas keep the response shape consistent and let OpenAPI generate
typed response models for each resource type.
"""

from typing import Generic, TypeVar

from pydantic import BaseModel

T = TypeVar("T")


class PaginatedResponse(BaseModel, Generic[T]):
    items: list[T]
    total: int
    skip: int
    limit: int
