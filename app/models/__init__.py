# Import all models here so Alembic can detect them
from app.models.attachment import TaskAttachment  # noqa: F401
from app.models.comment import Comment  # noqa: F401
from app.models.project import Project, ProjectMember, ProjectRole  # noqa: F401
from app.models.tag import Tag  # noqa: F401
from app.models.task import Task, TaskPriority, TaskStatus, task_tags  # noqa: F401
from app.models.user import User  # noqa: F401
