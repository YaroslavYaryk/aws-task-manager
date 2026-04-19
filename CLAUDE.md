# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## Commands

```bash
# Start full stack (builds images, runs migrations, starts app)
make up

# Stop all services
make down

# Rebuild containers after dependency changes
make build

# Tail application logs
make logs

# Shell into the running app container
make shell

# Create a new Alembic migration
make revision MSG="describe the change"

# Apply pending migrations
make migrate

# Roll back one migration
make downgrade

# Connect to PostgreSQL directly
make psql
```

Services after `make up`:
- App: http://localhost:8000
- API docs: http://localhost:8000/docs
- pgAdmin: http://localhost:5050 (admin@admin.com / admin)
- PostgreSQL port: 5433 (not 5432, to avoid local conflicts)

## Architecture

### Request flow

```
HTTP request
  → FastAPI router (/app/api/v1/router.py)
  → Endpoint function (/app/api/v1/endpoints/*.py)
  → Dependency injection: get_db() + get_current_user() (/app/api/deps.py)
  → CRUD layer (/app/crud/*.py)
  → SQLAlchemy async session → asyncpg → PostgreSQL
```

### Layer responsibilities

- **`/app/core/config.py`** — Pydantic Settings; all env vars flow through here
- **`/app/core/security.py`** — bcrypt password hashing, JWT encode/decode
- **`/app/db/session.py`** — AsyncEngine + AsyncSessionLocal (pool: 10 base, 20 overflow)
- **`/app/db/init_db.py`** — Seeds the first superuser on startup
- **`/app/models/`** — SQLAlchemy ORM models; `base.py` exports `Base` and `AsyncAttrs`
- **`/app/schemas/`** — Pydantic schemas; pattern is `XCreate`, `XUpdate`, `XRead` per resource
- **`/app/crud/`** — Generic `CRUDBase[Model, Create, Update]` in `base.py`; resource-specific overrides handle password hashing, membership checks, etc.
- **`/app/api/v1/endpoints/`** — Thin endpoint functions that call CRUD and return schemas

### Auth flow

JWT-based: login returns `access_token` (30 min) + `refresh_token` (7 days). `POST /api/v1/auth/refresh` exchanges a valid refresh token for a new access token. `get_current_user()` in `deps.py` decodes the Bearer token on every protected request.

### Data model key points

- All primary keys are UUIDs generated in Python (`uuid.uuid4`), not DB-generated serials (except `Tag`).
- `ProjectMember` is a full association object (not a bare secondary table) — it stores `role` and `joined_at`.
- Task/Project status and priority are stored as VARCHAR strings using enum `values_callable`; the Python enums live in the model files.
- `expire_on_commit=False` is set on the session — required for async to access attributes after commit.

### Migrations

Alembic migrations are in `/alembic/versions/`. The env.py reads `DATABASE_URL` from `.env` and runs async migrations via `asyncio.run()`. Raw SQL is used in migration files for full control. The `migrate` service in docker-compose runs `alembic upgrade head` before the app starts.

## Environment

Copy `.env.example` to `.env`. Key variables:

| Variable | Purpose |
|---|---|
| `DATABASE_URL` | asyncpg connection string |
| `SECRET_KEY` | JWT signing key |
| `ACCESS_TOKEN_EXPIRE_MINUTES` | Default 30 |
| `REFRESH_TOKEN_EXPIRE_DAYS` | Default 7 |
| `FIRST_SUPERUSER_EMAIL/PASSWORD` | Seeded on first startup |

## bcrypt version pin

`requirements.txt` pins `bcrypt>=3.1.0,<4.0.0`. The 4.x series breaks passlib's bcrypt backend — do not upgrade past 3.x.