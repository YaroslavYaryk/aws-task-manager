"""Tag model — simple lookup table used in a many-to-many with Task."""

from sqlalchemy import String
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.db.base import Base


class Tag(Base):
    __tablename__ = "tags"

    id: Mapped[int] = mapped_column(primary_key=True, autoincrement=True)
    name: Mapped[str] = mapped_column(String(50), unique=True, index=True)
    color: Mapped[str] = mapped_column(String(7), default="#6366f1")  # hex color

    tasks: Mapped[list["Task"]] = relationship(  # type: ignore[name-defined]
        "Task", secondary="task_tags", back_populates="tags"
    )

    def __repr__(self) -> str:
        return f"<Tag {self.name}>"
