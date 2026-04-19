"""
Application entry point.

Demonstrates:
- Lifespan context manager (replaces deprecated on_event startup/shutdown)
- Health-check endpoint for AWS ECS / ALB target-group health checks
- CORS middleware configuration
"""

import asyncio
import logging
import socket
import time
from contextlib import asynccontextmanager
from datetime import datetime

from alembic import command
from alembic.config import Config
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware

from app.api.v1.router import api_router
from app.core.config import settings
from app.db.init_db import init_db
from app.db.session import AsyncSessionLocal

logging.basicConfig(level=logging.INFO)
log = logging.getLogger(__name__)


def run_migrations():
    import subprocess
    result = subprocess.run(
        ["alembic", "upgrade", "head"],
        cwd="/app",
        capture_output=True,
        text=True,
    )
    if result.stdout:
        log.info("Migrations: %s", result.stdout)
    if result.returncode != 0:
        raise RuntimeError(f"Migrations failed: {result.stderr}")


async def ensure_database_exists():
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy import text

    default_url = settings.DATABASE_URL.rsplit("/", 1)[0] + "/postgres"
    engine = create_async_engine(default_url, isolation_level="AUTOCOMMIT")
    try:
        async with engine.connect() as conn:
            result = await conn.execute(
                text("SELECT 1 FROM pg_database WHERE datname = 'taskmanager'")
            )
            if not result.scalar():
                await conn.execute(text("CREATE DATABASE taskmanager"))
                log.info("Created database 'taskmanager'")
            else:
                log.info("Database 'taskmanager' already exists")
    finally:
        await engine.dispose()


def _setup_cloudwatch_logging() -> None:
    """Attach CloudWatchLogHandler to the root logger when enabled.

    The stream name embeds hostname + date so each container instance and
    each calendar day gets its own stream, avoiding sequence-token conflicts.
    """
    if not settings.CLOUDWATCH_ENABLED:
        return
    from app.services.cloudwatch import CloudWatchLogHandler

    date_str = datetime.utcnow().strftime("%Y/%m/%d")
    stream_name = f"{settings.CLOUDWATCH_LOG_STREAM}/{socket.gethostname()}/{date_str}"
    handler = CloudWatchLogHandler(
        log_group=settings.CLOUDWATCH_LOG_GROUP,
        stream_name=stream_name,
    )
    handler.setFormatter(logging.Formatter("%(levelname)s %(name)s %(message)s"))
    logging.getLogger().addHandler(handler)
    log.info("CloudWatch log handler attached → %s/%s", settings.CLOUDWATCH_LOG_GROUP, stream_name)


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Runs once at startup; teardown code goes after the yield."""
    log.info("Starting up %s …", settings.PROJECT_NAME)
    _setup_cloudwatch_logging()
    await ensure_database_exists()
    run_migrations()
    async with AsyncSessionLocal() as db:
        await init_db(db)
    yield
    log.info("Shutting down.")


app = FastAPI(
    title=settings.PROJECT_NAME,
    description=(
        "Task Management API — educational FastAPI project demonstrating "
        "async SQLAlchemy, JWT auth, CRUD patterns, and Docker / AWS ECS deployment."
    ),
    version="1.0.0",
    lifespan=lifespan,
)

# CORS — in production, replace "*" with your actual frontend origin
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(api_router)


# ── CloudWatch request metrics ────────────────────────────────────────────────
# Emits RequestCount, RequestLatency, and ErrorCount per path.
# Uses create_task (fire-and-forget) so metrics never delay the HTTP response.
@app.middleware("http")
async def cloudwatch_metrics_middleware(request: Request, call_next):
    start = time.monotonic()
    response = await call_next(request)
    if settings.CLOUDWATCH_ENABLED:
        from app.services.cloudwatch import put_metric

        latency_ms = (time.monotonic() - start) * 1000
        dims = {"Path": request.url.path, "Method": request.method}
        asyncio.create_task(put_metric("RequestCount", 1.0, "Count", dims))
        asyncio.create_task(put_metric("RequestLatency", latency_ms, "Milliseconds", dims))
        if response.status_code >= 500:
            asyncio.create_task(put_metric("ErrorCount", 1.0, "Count", dims))
    return response


# ── Health check ─────────────────────────────────────────────────────────────
# AWS ECS / ALB pings this endpoint to decide whether the task is healthy.
# Keep it fast — no DB call needed; if the app is up, this returns 200.
@app.get("/health", tags=["ops"])
async def health_check():
    return {"status": "ok"}
