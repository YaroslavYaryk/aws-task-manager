"""
SQLAlchemy declarative base.

AsyncAttrs mixin lets us await lazy-relationship attributes when needed
(though we prefer explicit eager-loading via selectinload in queries).
"""

from sqlalchemy.ext.asyncio import AsyncAttrs
from sqlalchemy.orm import DeclarativeBase


class Base(AsyncAttrs, DeclarativeBase):
    pass
