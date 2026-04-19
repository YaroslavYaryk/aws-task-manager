# How FastAPI + Pydantic + SQLAlchemy Work Together

This file walks through every core concept used in this project.
Read it top-to-bottom — each section builds on the previous one.

---

## Table of Contents

1. [The Big Picture](#1-the-big-picture)
2. [Pydantic — Data Validation](#2-pydantic--data-validation)
3. [SQLAlchemy — Database Models](#3-sqlalchemy--database-models)
4. [Async SQLAlchemy — Why and How](#4-async-sqlalchemy--why-and-how)
5. [Relationships Between Tables](#5-relationships-between-tables)
6. [Alembic — Migrations](#6-alembic--migrations)
7. [FastAPI — Routing and Request Handling](#7-fastapi--routing-and-request-handling)
8. [Dependency Injection](#8-dependency-injection)
9. [JWT Authentication Flow](#9-jwt-authentication-flow)
10. [The CRUD Pattern](#10-the-crud-pattern)
11. [How a Request Travels Through the App](#11-how-a-request-travels-through-the-app)
12. [Common Mistakes and Why We Avoid Them](#12-common-mistakes-and-why-we-avoid-them)

---

## 1. The Big Picture

A request to `POST /api/v1/projects/` passes through these layers:

```
HTTP Request
    │
    ▼
FastAPI Router          — matches the URL to a function
    │
    ▼
Dependency Injection    — opens a DB session, validates the JWT, loads the user
    │
    ▼
Pydantic (input)        — parses and validates the JSON body
    │
    ▼
Route Handler           — your actual business logic
    │
    ▼
CRUD layer              — builds and runs SQL queries via SQLAlchemy
    │
    ▼
PostgreSQL              — stores / retrieves data
    │
    ▼
Pydantic (output)       — serializes the SQLAlchemy object to JSON
    │
    ▼
HTTP Response
```

Three technologies, three responsibilities:
- **Pydantic** — validates data coming IN and serializes data going OUT
- **SQLAlchemy** — maps Python classes to DB tables; builds and runs queries
- **FastAPI** — wires everything together; handles HTTP, routing, DI

---

## 2. Pydantic — Data Validation

### What it does

Pydantic takes raw data (dict, JSON, a DB object) and produces a
validated Python object. If the data is wrong, it raises a detailed error
automatically — you never write `if not email or "@" not in email` yourself.

### BaseModel

```python
from pydantic import BaseModel

class ProjectCreate(BaseModel):
    name: str
    description: str | None = None
```

When FastAPI receives `{"name": "My Project", "description": null}` it
calls `ProjectCreate.model_validate(data)` and you get back a
`ProjectCreate` instance with typed attributes. Wrong types or missing
required fields → automatic 422 response, your code never runs.

### Field validation

```python
from pydantic import BaseModel, Field, field_validator

class UserCreate(BaseModel):
    email: EmailStr                          # validates email format
    username: str = Field(min_length=3,      # length constraint
                          max_length=50,
                          pattern=r"^[a-zA-Z0-9_-]+$")  # regex
    password: str = Field(min_length=8)

    @field_validator("password")
    @classmethod
    def password_strength(cls, v: str) -> str:
        if not any(c.isdigit() for c in v):
            raise ValueError("Password must contain at least one digit")
        return v  # always return the value (possibly modified)
```

### Three schema types per resource (the pattern used here)

```
UserCreate  — fields needed to CREATE a user (includes password)
UserUpdate  — all fields optional; only supplied fields are changed
UserRead    — what the API RETURNS (never the password hash)
```

This separation matters:
- You never accidentally expose `hashed_password` in a response
- Update endpoints only change what was sent (partial updates)
- Create endpoints can enforce required fields

### from_attributes — reading SQLAlchemy objects

By default Pydantic only reads plain dicts. To read a SQLAlchemy object:

```python
class UserRead(BaseModel):
    model_config = {"from_attributes": True}  # previously orm_mode=True in v1

    id: uuid.UUID
    email: str
```

With this, `UserRead.model_validate(user_orm_object)` works — Pydantic
reads `.id`, `.email` etc. as attributes instead of dict keys.

FastAPI calls this automatically when serializing response objects.

### Nested schemas

```python
class ProjectMemberRead(BaseModel):
    model_config = {"from_attributes": True}

    user: UserRead       # Pydantic walks into the .user relationship
    role: ProjectRole
    joined_at: datetime
```

Pydantic follows nested objects recursively. This is why eager-loading
relationships in SQLAlchemy matters — if `.user` isn't loaded, Pydantic
would trigger a lazy DB query (which fails in async context).

---

## 3. SQLAlchemy — Database Models

### What it does

SQLAlchemy maps Python classes to database tables. You write Python,
it writes SQL. It also manages the connection pool, transactions, and
result mapping.

### Declarative Base

```python
# app/db/base.py
from sqlalchemy.orm import DeclarativeBase
from sqlalchemy.ext.asyncio import AsyncAttrs

class Base(AsyncAttrs, DeclarativeBase):
    pass
```

Every model inherits from `Base`. SQLAlchemy uses `Base.metadata` to
know about all tables — Alembic reads this to generate migrations.

`AsyncAttrs` is a mixin that allows awaiting lazy-loaded relationships
when needed (though explicit eager loading is preferred).

### A model class = a DB table

```python
class User(Base):
    __tablename__ = "users"          # the actual table name in Postgres

    id: Mapped[uuid.UUID] = mapped_column(primary_key=True, default=uuid.uuid4)
    email: Mapped[str] = mapped_column(String(255), unique=True, index=True)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), server_default=func.now()
    )
```

`Mapped[T]` is SQLAlchemy 2.x's typed column declaration. It tells both
SQLAlchemy and your type checker the Python type of the attribute.

`mapped_column(...)` is where you set DB-level constraints:
- `primary_key=True` → PRIMARY KEY
- `unique=True` → UNIQUE constraint
- `index=True` → CREATE INDEX
- `nullable=False` (default when `Mapped[str]`, not `Mapped[str | None]`)
- `server_default=func.now()` → Postgres sets this, not Python

### Python default vs server_default

```python
# Python sets this — only works when inserting via Python code
default=uuid.uuid4

# Postgres sets this — works even with raw SQL inserts
server_default=func.now()
```

Use `server_default` for timestamps so they're always set correctly
regardless of how the row was inserted.

### Nullable columns

```python
full_name: Mapped[str | None] = mapped_column(String(255))  # nullable
email: Mapped[str] = mapped_column(String(255))              # NOT NULL
```

`str | None` (or `Optional[str]`) → SQLAlchemy creates a nullable column.
Plain `str` → NOT NULL.

---

## 4. Async SQLAlchemy — Why and How

### Why async?

FastAPI is built on async Python. If you use a regular (sync) SQLAlchemy
session, your DB query blocks the entire event loop — no other requests
can be handled while waiting for Postgres to respond.

With `AsyncSession`, FastAPI can handle other requests while waiting for
the DB, just like it does with any other I/O.

### The engine

```python
# app/db/session.py
from sqlalchemy.ext.asyncio import create_async_engine, AsyncSession, async_sessionmaker

engine = create_async_engine(
    "postgresql+asyncpg://user:pass@db:5432/taskmanager",
    pool_size=10,        # keep 10 connections open permanently
    max_overflow=20,     # allow up to 20 extra connections under load
    pool_pre_ping=True,  # test connection before use (handles stale connections)
)
```

`asyncpg` is the async Postgres driver. The `+asyncpg` in the URL tells
SQLAlchemy to use it. It replaces `psycopg2` (the sync driver).

### Session factory

```python
AsyncSessionLocal = async_sessionmaker(
    bind=engine,
    class_=AsyncSession,
    expire_on_commit=False,   # important — explained below
)
```

`async_sessionmaker` is a factory. Each call to `AsyncSessionLocal()`
creates a NEW session. Think of it like a database connection per request.

**`expire_on_commit=False`** — by default SQLAlchemy marks all loaded
objects as "expired" after a commit, meaning the next access fires a new
SELECT. In async code this would fail silently or require extra awaiting.
`expire_on_commit=False` keeps the objects readable after commit.

### Writing async queries

```python
from sqlalchemy import select

# SELECT * FROM users WHERE email = 'test@example.com'
result = await db.execute(select(User).where(User.email == email))
user = result.scalar_one_or_none()  # None if not found, raises if >1 row

# INSERT
db.add(new_user)
await db.commit()
await db.refresh(new_user)  # re-reads the row from DB (gets server_defaults)

# DELETE
await db.delete(user)
await db.commit()
```

You never write SQL strings. SQLAlchemy builds parameterized queries
automatically, preventing SQL injection.

### flush() vs commit()

```python
db.add(project)
await db.flush()    # sends INSERT to DB within the transaction
                    # row exists in the transaction, not yet permanent
                    # project.id is now available (needed to create ProjectMember)

db.add(membership)
await db.commit()   # makes BOTH the project and membership permanent atomically
```

`flush()` is useful when you need the generated ID of one row to create
another row in the same transaction, but you want both to commit together
(or both to roll back on failure).

---

## 5. Relationships Between Tables

### One-to-many

```python
class Project(Base):
    owner_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    owner: Mapped["User"] = relationship("User", back_populates="owned_projects")

class User(Base):
    owned_projects: Mapped[list["Project"]] = relationship(
        "Project", back_populates="owner", foreign_keys="Project.owner_id"
    )
```

`owner_id` is the actual FK column in the DB.
`owner` is a Python-only attribute — it doesn't exist in the DB.
SQLAlchemy joins the tables automatically when you access `.owner`.

`back_populates` keeps both sides in sync:
```python
project.owner         # → User object
user.owned_projects   # → list of Project objects
```

### Many-to-many (plain secondary table)

When the join table has NO extra columns (just two FKs):

```python
# Plain Table object — not a full model class
task_tags = Table(
    "task_tags",
    Base.metadata,
    Column("task_id", ForeignKey("tasks.id"), primary_key=True),
    Column("tag_id",  ForeignKey("tags.id"),  primary_key=True),
)

class Task(Base):
    tags: Mapped[list["Tag"]] = relationship("Tag", secondary=task_tags)

class Tag(Base):
    tasks: Mapped[list["Task"]] = relationship("Task", secondary=task_tags)
```

SQLAlchemy manages the join table automatically:
```python
task.tags.append(tag)   # inserts a row into task_tags
task.tags.remove(tag)   # deletes the row from task_tags
await db.commit()
```

### Many-to-many (association object)

When the join table HAS extra columns (like `role`, `joined_at`):

```python
class ProjectMember(Base):          # a full model, not just a Table
    __tablename__ = "project_members"

    project_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("projects.id"))
    user_id:    Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id"))
    role:       Mapped[ProjectRole]   # extra column
    joined_at:  Mapped[datetime]      # extra column

    project: Mapped["Project"] = relationship(...)
    user:    Mapped["User"]    = relationship(...)
```

You work with `ProjectMember` directly instead of using `secondary`.
This is more verbose but gives you full access to the extra columns.

### Lazy vs eager loading (critical in async)

By default SQLAlchemy uses lazy loading — it fetches relationships only
when you access them. In async context this FAILS:

```python
project = await db.get(Project, project_id)
print(project.owner.email)   # 💥 MissingGreenlet error — lazy load in async
```

The fix is explicit eager loading in your query:

```python
from sqlalchemy.orm import selectinload

result = await db.execute(
    select(Project)
    .options(
        selectinload(Project.owner),                              # load owner
        selectinload(Project.members).selectinload(ProjectMember.user),  # load members + their users
    )
    .where(Project.id == project_id)
)
project = result.scalar_one_or_none()

print(project.owner.email)   # ✅ already loaded, no extra query
```

`selectinload` runs a second SELECT ... WHERE id IN (...) — efficient
for one-to-many. It's the most common choice for async SQLAlchemy.

---

## 6. Alembic — Migrations

### What it does

Alembic tracks changes to your DB schema over time. Instead of manually
running `ALTER TABLE` commands, you write migration files that Alembic
applies in order.

### Why not just Base.metadata.create_all()?

`create_all()` creates tables but never alters them. If you add a column
to a model later, `create_all()` does nothing — the column won't appear
in the DB. Alembic generates `ALTER TABLE ADD COLUMN` for you.

### How env.py works

`alembic/env.py` is the bridge between Alembic and your app:

```python
import app.models          # import all models so Alembic sees them
from app.db.base import Base

target_metadata = Base.metadata   # Alembic compares this against the live DB
```

When you run `alembic revision --autogenerate`, Alembic:
1. Connects to the DB
2. Reads the current schema
3. Compares it against `Base.metadata`
4. Writes the diff as Python code in a new migration file

### The async trick

Alembic is synchronous. To use it with an async engine:

```python
async def run_migrations_online():
    connectable = create_async_engine(DATABASE_URL, poolclass=pool.NullPool)
    async with connectable.connect() as connection:
        await connection.run_sync(do_run_migrations)  # run sync code in async context

asyncio.run(run_migrations_online())
```

`run_sync` lets synchronous code (Alembic's DDL) run inside an async
connection.

### Raw SQL in migrations

Autogenerate doesn't handle PostgreSQL enum types well — it may try to
create them twice. Safer to use raw SQL:

```python
def upgrade():
    op.execute("CREATE TYPE project_role AS ENUM ('owner', 'admin', 'member')")
    op.execute("""
        CREATE TABLE project_members (
            ...
            role project_role NOT NULL DEFAULT 'member'
        )
    """)

def downgrade():
    op.execute("DROP TABLE project_members")
    op.execute("DROP TYPE project_role")
```

---

## 7. FastAPI — Routing and Request Handling

### Creating the app

```python
app = FastAPI(title="TaskManager API")
```

### Routers

Instead of registering every route on `app` directly, routes are grouped
into `APIRouter` objects and then included:

```python
# projects.py
router = APIRouter(prefix="/projects", tags=["projects"])

@router.post("/")          # full path: /api/v1/projects/
@router.get("/{project_id}")

# router.py
api_router = APIRouter(prefix="/api/v1")
api_router.include_router(projects.router)

# main.py
app.include_router(api_router)
```

`prefix` stacks — the final URL is `/api/v1` + `/projects` + `/`.

`tags` group routes in the auto-generated `/docs` Swagger UI.

### Response model

```python
@router.post("/", response_model=ProjectReadWithMembers)
async def create_project(...):
    return project_orm_object   # SQLAlchemy object
```

`response_model` tells FastAPI:
1. What shape the response should be (used in Swagger docs)
2. To call `ProjectReadWithMembers.model_validate(result)` on the return value
3. To strip any fields not in the schema (security — you can't accidentally leak data)

### Status codes

```python
@router.post("/", status_code=status.HTTP_201_CREATED)   # 201 Created
@router.delete("/{id}", status_code=status.HTTP_204_NO_CONTENT)  # 204 No Content
```

By default FastAPI returns 200 OK. Override with `status_code`.

### Raising HTTP errors

```python
from fastapi import HTTPException

raise HTTPException(status_code=404, detail="Project not found")
raise HTTPException(
    status_code=401,
    detail="Could not validate credentials",
    headers={"WWW-Authenticate": "Bearer"},  # standard auth header
)
```

FastAPI catches `HTTPException` and turns it into the correct HTTP response.

---

## 8. Dependency Injection

### The concept

Instead of each route creating its own DB session and parsing its own
token, you declare *dependencies* — reusable functions FastAPI calls
automatically before your route handler runs.

### get_db — one session per request

```python
async def get_db():
    async with AsyncSessionLocal() as session:
        yield session
        # session is closed here, after the response is sent
```

This is an async generator. `yield` pauses it and gives the session to
your route. After the response is sent, FastAPI resumes the generator
past the `yield`, which runs the `async with` cleanup code (closing the
session, rolling back uncommitted transactions on error).

Usage:
```python
async def my_route(db: AsyncSession = Depends(get_db)):
    ...
```

### Chained dependencies

Dependencies can depend on other dependencies:

```python
async def get_current_user(
    token: str = Depends(oauth2_scheme),  # reads Authorization header
    db: AsyncSession = Depends(get_db),   # needs its own DB session
) -> User:
    payload = decode_token(token)
    return await crud.user.get(db, id=payload["sub"])

async def get_current_active_user(
    current_user: User = Depends(get_current_user),  # chains to above
) -> User:
    if not current_user.is_active:
        raise HTTPException(400, "Inactive user")
    return current_user
```

FastAPI builds the full dependency tree and calls them in the right order.
If any raises `HTTPException`, the chain stops and your route never runs.

### dependencies= on the decorator (no parameter needed)

When you need the side effect but don't need the return value:

```python
@router.delete(
    "/{tag_id}",
    dependencies=[Depends(get_current_superuser)]  # runs the check, result ignored
)
async def delete_tag(tag_id: int, db: AsyncSession = Depends(get_db)):
    ...
```

---

## 9. JWT Authentication Flow

### What is a JWT?

A JSON Web Token is a signed string: `header.payload.signature`

```
eyJhbGciOiJIUzI1NiJ9   ← header  (algorithm)
.eyJzdWIiOiJ1c2VyLWlkIn0  ← payload (user id, expiry)
.SflKxwRJSMeKKF2QT4fwpMeJf  ← signature (proves it wasn't tampered with)
```

The server signs it with a secret key. Anyone can READ the payload
(it's just base64), but only the server can create a valid signature.
This means you don't need to look up the token in the DB — you verify
the signature and trust the payload.

### Access token vs refresh token

```
Access token:  short-lived (30 min) — used on every API call
Refresh token: long-lived (7 days)  — used only to get a new access token
```

Why two tokens? If an access token is stolen, it expires quickly.
The refresh token is sent less often (only to `/auth/refresh`), so it's
harder to steal. On logout, you'd invalidate the refresh token.

### The flow

```
1. POST /auth/login  {email, password}
        ↓
   Server verifies password, returns:
   {access_token: "eyJ...", refresh_token: "eyJ..."}

2. Client stores both tokens (localStorage, httpOnly cookie, etc.)

3. Every API request:
   Authorization: Bearer eyJ...   ← access_token in header

4. When access_token expires (401 response):
   POST /auth/refresh  {refresh_token: "eyJ..."}
        ↓
   Server returns new access_token + refresh_token
```

### How the token is verified per request

```python
oauth2_scheme = OAuth2PasswordBearer(tokenUrl="/api/v1/auth/login")

async def get_current_user(
    token: str = Depends(oauth2_scheme),  # extracts Bearer token from header
    db: AsyncSession = Depends(get_db),
):
    payload = jwt.decode(token, SECRET_KEY, algorithms=["HS256"])
    # payload = {"sub": "user-uuid", "type": "access", "exp": 1234567890}

    if payload["type"] != "access":       # reject refresh tokens used as access
        raise HTTPException(401, ...)

    user = await crud.user.get(db, id=payload["sub"])
    return user
```

The `type` field in the payload prevents using a refresh token as an
access token (they have different lifetimes and purposes).

---

## 10. The CRUD Pattern

### Why a CRUD layer?

Route handlers should be thin — just HTTP concerns (status codes, input,
output). DB logic lives in CRUD classes. This makes the code:

- Testable — you can test CRUD functions directly without HTTP
- Reusable — two routes can call the same CRUD function
- Readable — route handlers read like a list of steps, not SQL

### Generic base class

```python
class CRUDBase(Generic[ModelType, CreateType, UpdateType]):
    def __init__(self, model: Type[ModelType]):
        self.model = model

    async def get(self, db, id) -> ModelType | None:
        result = await db.execute(select(self.model).where(self.model.id == id))
        return result.scalar_one_or_none()

    async def create(self, db, *, obj_in: CreateType) -> ModelType:
        data = obj_in.model_dump()
        db_obj = self.model(**data)
        db.add(db_obj)
        await db.commit()
        await db.refresh(db_obj)
        return db_obj
```

`Generic[ModelType, CreateType, UpdateType]` makes this class typed.
When you do `CRUDUser(User)` you get a class where `get()` returns `User`,
`create()` takes `UserCreate`, etc. Your type checker understands this.

### Subclassing for custom logic

```python
class CRUDUser(CRUDBase[User, UserCreate, UserUpdate]):

    # Override create — we need to hash the password first
    async def create(self, db, *, obj_in: UserCreate) -> User:
        db_obj = User(
            email=obj_in.email,
            hashed_password=hash_password(obj_in.password),  # ← custom
        )
        db.add(db_obj)
        await db.commit()
        return db_obj

    # Add a method that doesn't exist on the base
    async def get_by_email(self, db, *, email: str) -> User | None:
        result = await db.execute(select(User).where(User.email == email))
        return result.scalar_one_or_none()

user = CRUDUser(User)  # singleton — one instance used everywhere
```

### Singleton instances

```python
# app/crud/__init__.py
from app.crud.user    import user     # CRUDUser instance
from app.crud.project import project  # CRUDProject instance
from app.crud.task    import task
```

In route handlers:
```python
import app.crud as crud

await crud.user.get_by_email(db, email="test@example.com")
await crud.project.create_with_owner(db, obj_in=project_in, owner_id=user.id)
```

No instantiation needed — CRUD objects hold no state (the DB session
is passed per call), so one instance is safe to share.

---

## 11. How a Request Travels Through the App

Let's trace `POST /api/v1/projects/` with body `{"name": "My Project"}`:

```
1. FastAPI receives the HTTP request
   └─ matches route: projects.router POST "/"

2. Dependency resolution (before the handler runs)
   ├─ oauth2_scheme: reads "Authorization: Bearer eyJ..." header
   ├─ get_db():      opens an AsyncSession from the pool
   ├─ get_current_user():
   │    ├─ decodes the JWT
   │    ├─ queries DB: SELECT * FROM users WHERE id = 'uuid'
   │    └─ returns User object
   └─ get_current_active_user():
        └─ checks user.is_active == True

3. Pydantic parses the request body
   └─ ProjectCreate.model_validate({"name": "My Project"})
      → ProjectCreate(name="My Project", description=None)

4. Route handler runs: create_project(project_in, db, current_user)
   └─ calls crud.project.create_with_owner(db, obj_in=project_in, owner_id=current_user.id)

5. CRUD layer (create_with_owner):
   ├─ Project(**project_in.model_dump(), owner_id=current_user.id)
   ├─ db.add(project)
   ├─ await db.flush()          ← project.id available
   ├─ ProjectMember(project_id=project.id, user_id=current_user.id, role=OWNER)
   ├─ db.add(membership)
   ├─ await db.commit()         ← both rows in DB
   └─ return get_with_relations(db, project.id)
        └─ SELECT project + owner + members + members.user (one query each)

6. Return value travels back up to FastAPI
   └─ FastAPI calls ProjectReadWithMembers.model_validate(project_orm_object)
      └─ Pydantic walks the object, reads all attributes, builds the dict

7. FastAPI serializes to JSON and sends HTTP 201 response

8. Dependency cleanup
   └─ get_db() generator resumes past yield → session.close()
```

---

## 12. Common Mistakes and Why We Avoid Them

### ❌ Lazy loading in async

```python
project = await db.get(Project, id)
print(project.owner.email)  # 💥 triggers a lazy DB query outside an async context
```

**Fix:** Always use `selectinload()` or `joinedload()` in your query for
any relationship you'll access.

### ❌ Committing before you need to read the related data

```python
db.add(project)
await db.commit()
return project          # .owner is expired, accessing it = new query needed
```

**Fix:** Either use `expire_on_commit=False` (already done) or re-fetch
with `get_with_relations()` after commit.

### ❌ Using the same Pydantic schema for input and output

```python
class User(BaseModel):
    email: str
    hashed_password: str    # leaked in the response!
```

**Fix:** Separate `UserCreate`, `UserUpdate`, `UserRead` schemas.

### ❌ Not using `exclude_unset=True` in partial updates

```python
# Wrong — sets all fields, including ones the client didn't send
update_data = obj_in.model_dump()

# Right — only updates fields that were actually sent
update_data = obj_in.model_dump(exclude_unset=True)
```

Without `exclude_unset=True`, sending `{"name": "New Name"}` would
overwrite `description` with `None` even though the client didn't
intend to change it.

### ❌ Opening a DB session outside of a request

```python
# Wrong — session leaks, no cleanup
db = AsyncSessionLocal()
users = await db.execute(select(User))
```

**Fix:** Always use the context manager:

```python
async with AsyncSessionLocal() as db:
    users = await db.execute(select(User))
# session automatically closed here
```

Or better — use `Depends(get_db)` in routes so FastAPI manages the lifecycle.

### ❌ Blocking calls in async routes

```python
async def my_route():
    time.sleep(5)          # 💥 blocks the entire event loop
    result = requests.get(url)  # 💥 sync HTTP call blocks event loop
```

**Fix:** Use async equivalents:

```python
import asyncio
import httpx

async def my_route():
    await asyncio.sleep(5)               # ✅ yields control to other requests
    async with httpx.AsyncClient() as c:
        result = await c.get(url)        # ✅ async HTTP
```

---

## Quick Reference

```
app/
├── core/
│   ├── config.py       — Settings (reads from .env via pydantic-settings)
│   └── security.py     — JWT create/decode, bcrypt hash/verify
├── db/
│   ├── base.py         — DeclarativeBase (all models inherit this)
│   ├── session.py      — AsyncEngine + AsyncSessionLocal factory
│   └── init_db.py      — seeds first superuser on startup
├── models/             — SQLAlchemy ORM classes (= DB tables)
├── schemas/            — Pydantic schemas (= API input/output shapes)
├── crud/               — DB query logic (select, insert, update, delete)
│   └── base.py         — Generic CRUDBase[Model, Create, Update]
├── api/
│   ├── deps.py         — get_db, get_current_user, get_current_active_user
│   └── v1/endpoints/   — Route handlers (thin: validate → crud → return)
└── main.py             — FastAPI app, routers, middleware, lifespan
alembic/
└── versions/           — Migration files (schema change history)
```
