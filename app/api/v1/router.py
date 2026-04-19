from fastapi import APIRouter

from app.api.v1.endpoints import attachments, auth, comments, projects, tags, tasks, users

api_router = APIRouter(prefix="/api/v1")

api_router.include_router(auth.router)
api_router.include_router(users.router)
api_router.include_router(projects.router)
api_router.include_router(tasks.router)         # /projects/{id}/tasks  +  /tasks/{id}
api_router.include_router(comments.router)      # /tasks/{id}/comments  +  /comments/{id}
api_router.include_router(tags.router)
api_router.include_router(attachments.router)   # /tasks/{id}/attachments  +  /attachments/{id}
