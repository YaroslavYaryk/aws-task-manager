# TaskManager API

A production-grade REST API built with **FastAPI**, **PostgreSQL**, and **Docker**, deployable to **AWS ECS Fargate**. Built as a hands-on learning project covering async Python, JWT auth, and the full AWS ecosystem.

## Tech stack

| Layer | Technology |
|---|---|
| API framework | FastAPI + Uvicorn |
| Database | PostgreSQL 16 via SQLAlchemy (async) + asyncpg |
| Migrations | Alembic |
| Auth | JWT — access token (30 min) + refresh token (7 days) |
| Token store / cache | Redis (ElastiCache Serverless in production) |
| File storage | AWS S3 (presigned URLs — files never pass through the server) |
| Notifications | AWS SQS (FIFO) → worker process → AWS SES |
| Monitoring | AWS CloudWatch (custom metrics + log shipping) |
| Containerisation | Docker (multi-stage build) + Docker Compose |
| Deployment | AWS ECS Fargate behind an ALB |

## Features

- **Projects** — create and manage projects, invite members with roles
- **Tasks** — full CRUD with status, priority, due dates, and assignees
- **Comments** — threaded comments on tasks
- **Tags** — label tasks across projects
- **File attachments** — upload files directly to S3 via presigned URLs
- **Email notifications** — async email on task assignment via SQS → SES
- **Response caching** — Redis-backed cache for project listings
- **Logout / token revocation** — refresh tokens are stateful in Redis

## Project structure

```
.
├── app/
│   ├── api/v1/endpoints/   # Route handlers (auth, users, projects, tasks, ...)
│   ├── core/               # Config (Pydantic Settings) and JWT/bcrypt security
│   ├── crud/               # Generic CRUDBase + resource-specific overrides
│   ├── db/                 # Async SQLAlchemy engine, session, DB init
│   ├── models/             # SQLAlchemy ORM models
│   ├── schemas/            # Pydantic request/response schemas
│   └── services/           # AWS clients: S3, SQS, SES, CloudWatch, Redis
├── worker/
│   └── main.py             # SQS consumer — polls queue, sends emails via SES
├── alembic/                # Database migrations
├── docker-compose.yml      # Local dev stack
├── Dockerfile              # Multi-stage build (builder + runtime, non-root user)
├── Makefile                # Dev shortcuts
└── AWS_DEPLOYMENT_GUIDE.md # Full AWS setup reference
```

## Local development

**Prerequisites:** Docker and Docker Compose installed.

```bash
# 1. Copy and fill in environment variables
cp .env.example .env

# 2. Start the full stack (builds images, runs migrations, seeds superuser)
make up

# 3. Tail logs
make logs
```

Services after `make up`:

| Service | URL |
|---|---|
| API | http://localhost:8000 |
| Interactive docs (Swagger) | http://localhost:8000/docs |
| pgAdmin | http://localhost:5050 |
| PostgreSQL | localhost:5433 |
| Redis | localhost:6380 |

Default superuser credentials are set via `FIRST_SUPERUSER_EMAIL` and `FIRST_SUPERUSER_PASSWORD` in `.env`.

## Make commands

```bash
make up          # Build images and start all services in the background
make down        # Stop and remove containers
make build       # Rebuild images after dependency changes
make logs        # Tail app container logs
make shell       # Open a bash shell inside the running app container
make migrate     # Apply pending Alembic migrations
make revision MSG="describe change"  # Generate a new migration
make downgrade   # Roll back one migration
make psql        # Connect to PostgreSQL directly
```

## Environment variables

Copy `.env.example` to `.env`. Key variables:

| Variable | Description |
|---|---|
| `DATABASE_URL` | asyncpg connection string |
| `SECRET_KEY` | JWT signing key — use a long random string in production |
| `REDIS_URL` | `redis://` for local, `rediss://` (TLS) for ElastiCache |
| `AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY` | Local dev only — leave blank in ECS (uses task role) |
| `AWS_S3_BUCKET` | S3 bucket name for file attachments |
| `SQS_QUEUE_URL` | Full HTTPS URL of the SQS FIFO queue |
| `SES_FROM_EMAIL` | Verified sender address in SES |
| `CLOUDWATCH_ENABLED` | `true` to ship metrics and logs to CloudWatch |

See `.env.example` for all variables with descriptions.

## API overview

All endpoints are under `/api/v1`. Interactive docs available at `/docs`.

| Resource | Endpoints |
|---|---|
| Auth | `POST /auth/login`, `/auth/refresh`, `/auth/logout` |
| Users | `GET/PATCH /users/me`, `GET /users/{id}` |
| Projects | Full CRUD + member management |
| Tasks | Full CRUD under projects + standalone `GET/PATCH/DELETE /tasks/{id}` |
| Comments | CRUD under tasks |
| Tags | CRUD + attach/detach to tasks |
| Attachments | Presigned upload URL, register, list, delete |

Health check: `GET /health` — used by the ALB target group.

## AWS deployment

This project is designed to run on **ECS Fargate** behind an **Application Load Balancer**. The full setup — VPC, IAM, RDS, ECR, ECS, ALB, ACM, Secrets Manager, S3, SQS, SES, ElastiCache, CloudWatch, and EC2 concepts — is documented in detail in [`AWS_DEPLOYMENT_GUIDE.md`](./AWS_DEPLOYMENT_GUIDE.md).

**AWS services used:**

- **ECS Fargate** — runs the API container and the worker container (same image, different command)
- **RDS PostgreSQL** — managed database in a private subnet
- **ElastiCache (Redis)** — token revocation store and response cache
- **S3** — file attachment storage via presigned URLs
- **SQS** — decouples task assignment events from email delivery
- **SES** — transactional email delivery
- **ALB** — load balancing and SSL termination
- **ACM** — SSL certificate (auto-renewing)
- **Secrets Manager** — injects credentials into containers at startup
- **CloudWatch** — application logs and custom metrics (request count, latency, errors)

## Key architectural decisions

**Presigned S3 URLs** — file bytes never pass through the API server. The client uploads directly to S3 using a time-limited signed URL. No memory pressure, no file size limits on the server.

**SQS between API and SES** — email sending is fully decoupled. The API publishes a message and returns immediately. The worker retries independently. If SES is down, messages wait in the queue.

**Stateful refresh tokens via Redis** — logout actually works. Each refresh token has a unique JTI stored in Redis. Logout deletes the JTI; any subsequent token refresh returns 401. Access tokens remain stateless (30-minute window).

**`expire_on_commit=False`** — required for async SQLAlchemy to access model attributes after `db.commit()` without triggering lazy loads that would fail on a closed session.

**bcrypt pinned to `<4.0.0`** — passlib's bcrypt backend is incompatible with bcrypt 4.x. The pin is intentional.
