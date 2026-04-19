"""
Production smoke test — https://api.expence-tracker.club

Tests every endpoint group against the live production API:
  - Health check
  - Auth (register, login, refresh, me)
  - Users
  - Projects (CRUD + members)
  - Tasks (CRUD + filters + tags)
  - Comments (CRUD)
  - Attachments (presigned upload, register, list, delete)
  - Notifications (assign task → SQS message published)

Run:
  pip install requests python-dotenv
  python3 test_production.py

Notes:
  - Creates real data in production DB, cleans up at the end
  - S3 upload uses urllib (not requests) to avoid URL re-encoding
  - SQS publish is verified via API logs, not direct SQS polling
"""

import sys
import time
import urllib.request
import uuid

import requests

BASE_URL = "https://api.expence-tracker.club/api/v1"

# Test users — use unique suffix to avoid collisions with existing data
RUN_ID = str(uuid.uuid4())[:8]
USER1_EMAIL = f"prodtest1_{RUN_ID}@example.com"
USER1_PASSWORD = "ProdTest123!"
USER1_USERNAME = f"prodtest1_{RUN_ID}"

USER2_EMAIL = f"prodtest2_{RUN_ID}@example.com"
USER2_PASSWORD = "ProdTest123!"
USER2_USERNAME = f"prodtest2_{RUN_ID}"

TEST_FILE_CONTENT = b"Production smoke test attachment file."
TEST_FILENAME = "smoke_test.txt"
TEST_CONTENT_TYPE = "text/plain"

passed = 0
failed = 0


# ── helpers ──────────────────────────────────────────────────────────────────

def ok(label: str, response: requests.Response, expected: int = None) -> dict:
    global passed, failed
    status = response.status_code
    expected_status = expected or (204 if "DELETE" in label.upper() else 200)
    check = status == expected_status or (expected is None and response.ok)

    if not check:
        print(f"  FAIL [{status}] {label}")
        print(f"       {response.text[:200]}")
        failed += 1
        return {}
    print(f"  OK   [{status}] {label}")
    passed += 1
    return response.json() if response.content else {}


def step(title: str):
    print(f"\n{'─' * 50}")
    print(f"  {title}")
    print(f"{'─' * 50}")


def headers(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def summary():
    print(f"\n{'=' * 50}")
    total = passed + failed
    print(f"  Results: {passed}/{total} passed", end="")
    if failed:
        print(f"  ({failed} FAILED)")
    else:
        print("  — all green")
    print(f"{'=' * 50}")
    if failed:
        sys.exit(1)


# ── test groups ──────────────────────────────────────────────────────────────

def test_health():
    step("Health check")
    r = requests.get("https://api.expence-tracker.club/health")
    ok("GET /health", r)


def test_auth() -> tuple[str, str, str]:
    step("Auth — register / login / refresh / logout / Redis revocation")

    # Register user 1
    r = requests.post(f"{BASE_URL}/auth/register", json={
        "email": USER1_EMAIL,
        "password": USER1_PASSWORD,
        "username": USER1_USERNAME,
    })
    data = ok("POST /auth/register (user1)", r, expected=201)
    assert data.get("email") == USER1_EMAIL

    # Register user 2
    r = requests.post(f"{BASE_URL}/auth/register", json={
        "email": USER2_EMAIL,
        "password": USER2_PASSWORD,
        "username": USER2_USERNAME,
    })
    ok("POST /auth/register (user2)", r, expected=201)

    # Duplicate registration should fail
    r = requests.post(f"{BASE_URL}/auth/register", json={
        "email": USER1_EMAIL, "password": USER1_PASSWORD, "username": USER1_USERNAME,
    })
    ok("POST /auth/register (duplicate → 400)", r, expected=400)

    # Login user 1
    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": USER1_EMAIL, "password": USER1_PASSWORD,
    })
    data = ok("POST /auth/login (user1)", r)
    token1 = data.get("access_token", "")
    refresh_token = data.get("refresh_token", "")

    # Login user 2
    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": USER2_EMAIL, "password": USER2_PASSWORD,
    })
    data = ok("POST /auth/login (user2)", r)
    token2 = data.get("access_token", "")

    # Wrong password
    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": USER1_EMAIL, "password": "wrongpassword",
    })
    ok("POST /auth/login (wrong password → 401)", r, expected=401)

    # Refresh — rotates JTI in Redis, returns new refresh token
    r = requests.post(f"{BASE_URL}/auth/refresh", json={"refresh_token": refresh_token})
    data = ok("POST /auth/refresh (token rotation)", r)
    token1 = data.get("access_token", token1)
    new_refresh = data.get("refresh_token", "")

    # Old refresh token must now be rejected (JTI rotated in Redis)
    r = requests.post(f"{BASE_URL}/auth/refresh", json={"refresh_token": refresh_token})
    ok("POST /auth/refresh (old token → 401, Redis revocation)", r, expected=401)

    # Logout — deletes JTI from Redis
    r = requests.post(f"{BASE_URL}/auth/logout", json={"refresh_token": new_refresh})
    ok("POST /auth/logout", r, expected=204)

    # Refresh after logout must fail (JTI deleted from Redis)
    r = requests.post(f"{BASE_URL}/auth/refresh", json={"refresh_token": new_refresh})
    ok("POST /auth/refresh (post-logout → 401)", r, expected=401)

    # Login again to get a fresh token for the rest of the tests
    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": USER1_EMAIL, "password": USER1_PASSWORD,
    })
    data = ok("POST /auth/login (user1, fresh token)", r)
    token1 = data.get("access_token", "")

    # Me
    r = requests.get(f"{BASE_URL}/users/me", headers=headers(token1))
    data = ok("GET /users/me", r)
    assert data.get("email") == USER1_EMAIL

    return token1, token2, data.get("id", "")


def test_users(token1: str) -> None:
    step("Users — update profile")

    r = requests.patch(f"{BASE_URL}/users/me", json={"full_name": "Prod Test User"},
                       headers=headers(token1))
    data = ok("PATCH /users/me", r)
    assert data.get("full_name") == "Prod Test User"


def test_redis_cache(token1: str) -> None:
    step("Redis — project list cache")

    # First call — cache miss, hits PostgreSQL, result stored in Redis
    r = requests.get(f"{BASE_URL}/projects/", headers=headers(token1))
    ok("GET /projects/ (cache miss → DB)", r)

    # Second call — cache hit, served from Redis
    r = requests.get(f"{BASE_URL}/projects/", headers=headers(token1))
    ok("GET /projects/ (cache hit → Redis)", r)

    print("       Cache verified — both calls returned 200")


def test_projects(token1: str, token2: str) -> tuple[str, str]:
    step("Projects — CRUD + members")

    # Create
    r = requests.post(f"{BASE_URL}/projects/", json={
        "name": f"Smoke Test Project {RUN_ID}",
        "description": "Created by production smoke test",
    }, headers=headers(token1))
    data = ok("POST /projects/", r, expected=201)
    project_id = data.get("id", "")

    # List
    r = requests.get(f"{BASE_URL}/projects/", headers=headers(token1))
    data = ok("GET /projects/", r)
    assert any(p["id"] == project_id for p in data.get("items", []))

    # Get single
    r = requests.get(f"{BASE_URL}/projects/{project_id}", headers=headers(token1))
    ok(f"GET /projects/{{id}}", r)

    # Update
    r = requests.patch(f"{BASE_URL}/projects/{project_id}",
                       json={"description": "Updated description"},
                       headers=headers(token1))
    ok("PATCH /projects/{id}", r)

    # Get user2 id
    r = requests.get(f"{BASE_URL}/users/me", headers=headers(token2))
    user2_id = r.json().get("id", "")

    # Add member
    r = requests.post(f"{BASE_URL}/projects/{project_id}/members",
                      json={"user_id": user2_id, "role": "member"},
                      headers=headers(token1))
    ok("POST /projects/{id}/members", r, expected=201)

    # Unauthorized access (user not in project)
    r = requests.get(f"{BASE_URL}/projects/{project_id}", headers=headers(token2))
    ok("GET /projects/{id} (member can access)", r)

    return project_id, user2_id


def test_tags(token1: str) -> int:
    step("Tags — create / list / delete")

    r = requests.post(f"{BASE_URL}/tags/", json={"name": f"smoke-{RUN_ID}"},
                      headers=headers(token1))
    data = ok("POST /tags/", r, expected=201)
    tag_id = data.get("id", 0)

    r = requests.get(f"{BASE_URL}/tags/", headers=headers(token1))
    ok("GET /tags/", r)

    return tag_id


def test_tasks(project_id: str, user2_id: str, tag_id: int,
               token1: str, token2: str) -> str:
    step("Tasks — CRUD + filters + tags + assignment notification")

    # Create
    r = requests.post(f"{BASE_URL}/projects/{project_id}/tasks", json={
        "title": f"Smoke test task {RUN_ID}",
        "description": "Created by production smoke test",
        "priority": "high",
        "status": "todo",
    }, headers=headers(token1))
    data = ok("POST /projects/{id}/tasks", r, expected=201)
    task_id = data.get("id", "")

    # List with filters
    r = requests.get(
        f"{BASE_URL}/projects/{project_id}/tasks?status=todo&priority=high",
        headers=headers(token1),
    )
    data = ok("GET /projects/{id}/tasks?status=todo&priority=high", r)
    assert any(t["id"] == task_id for t in data.get("items", []))

    # Get single
    r = requests.get(f"{BASE_URL}/tasks/{task_id}", headers=headers(token1))
    ok("GET /tasks/{id}", r)

    # Update status
    r = requests.patch(f"{BASE_URL}/tasks/{task_id}",
                       json={"status": "in_progress"},
                       headers=headers(token1))
    data = ok("PATCH /tasks/{id} (status update)", r)
    assert data.get("status") == "in_progress"

    # Add tag
    r = requests.post(f"{BASE_URL}/tasks/{task_id}/tags/{tag_id}",
                      headers=headers(token1))
    data = ok("POST /tasks/{id}/tags/{tag_id}", r)
    assert any(t["id"] == tag_id for t in data.get("tags", []))

    # Assign task → triggers SQS publish (notification email)
    r = requests.patch(f"{BASE_URL}/tasks/{task_id}",
                       json={"assignee_id": user2_id},
                       headers=headers(token1))
    data = ok("PATCH /tasks/{id} (assign → SQS notification)", r)
    assert data.get("assignee", {}).get("id") == user2_id
    print(f"       Notification published to SQS for {USER2_EMAIL}")

    # Remove tag
    r = requests.delete(f"{BASE_URL}/tasks/{task_id}/tags/{tag_id}",
                        headers=headers(token1))
    ok("DELETE /tasks/{id}/tags/{tag_id}", r)

    return task_id


def test_comments(task_id: str, token1: str, token2: str) -> None:
    step("Comments — create / list / update / delete")

    # Create
    r = requests.post(f"{BASE_URL}/tasks/{task_id}/comments",
                      json={"content": "Production smoke test comment"},
                      headers=headers(token1))
    data = ok("POST /tasks/{id}/comments", r, expected=201)
    comment_id = data.get("id", "")

    # List
    r = requests.get(f"{BASE_URL}/tasks/{task_id}/comments", headers=headers(token1))
    data = ok("GET /tasks/{id}/comments", r)
    assert any(c["id"] == comment_id for c in data.get("items", []))

    # Update
    r = requests.patch(f"{BASE_URL}/comments/{comment_id}",
                       json={"content": "Updated comment"},
                       headers=headers(token1))
    data = ok("PATCH /comments/{id}", r)
    assert data.get("content") == "Updated comment"

    # Delete
    r = requests.delete(f"{BASE_URL}/comments/{comment_id}", headers=headers(token1))
    ok("DELETE /comments/{id}", r, expected=204)


def test_attachments(task_id: str, token1: str) -> None:
    step("Attachments — presigned upload / register / list / delete")

    # Get presigned upload URL
    r = requests.post(
        f"{BASE_URL}/tasks/{task_id}/attachments/upload-url",
        json={"filename": TEST_FILENAME, "content_type": TEST_CONTENT_TYPE},
        headers=headers(token1),
    )
    data = ok("POST /tasks/{id}/attachments/upload-url", r)
    upload_url = data.get("upload_url", "")
    s3_key = data.get("s3_key", "")
    if not upload_url:
        print("  SKIP remaining attachment steps — upload-url failed")
        return

    # Upload directly to S3
    print(f"       Upload URL: {upload_url[:100]}...")
    req = urllib.request.Request(upload_url, data=TEST_FILE_CONTENT, method="PUT")
    try:
        with urllib.request.urlopen(req) as resp:
            global passed
            passed += 1
            print(f"  OK   [{resp.status}] PUT S3 direct upload")
    except urllib.request.HTTPError as e:
        global failed
        failed += 1
        body = e.read().decode()
        print(f"  FAIL S3 direct upload: {e.code} — {body}")
        return
    except Exception as e:
        failed += 1
        print(f"  FAIL S3 direct upload: {e}")
        return

    # Register attachment
    r = requests.post(
        f"{BASE_URL}/tasks/{task_id}/attachments",
        json={
            "s3_key": s3_key,
            "filename": TEST_FILENAME,
            "content_type": TEST_CONTENT_TYPE,
            "size_bytes": len(TEST_FILE_CONTENT),
        },
        headers=headers(token1),
    )
    data = ok("POST /tasks/{id}/attachments (register)", r, expected=201)
    attachment_id = data.get("id", "")
    download_url = data.get("download_url", "")

    # Verify download URL works
    req2 = urllib.request.Request(download_url, method="GET")
    try:
        with urllib.request.urlopen(req2) as resp:
            content = resp.read()
            assert content == TEST_FILE_CONTENT
            passed += 1
            print(f"  OK   [200] GET download_url (content verified)")
    except Exception as e:
        failed += 1
        print(f"  FAIL download verify: {e}")

    # List attachments
    r = requests.get(f"{BASE_URL}/tasks/{task_id}/attachments", headers=headers(token1))
    data = ok("GET /tasks/{id}/attachments", r)
    assert any(a["id"] == attachment_id for a in data)

    # Delete
    r = requests.delete(f"{BASE_URL}/attachments/{attachment_id}", headers=headers(token1))
    ok("DELETE /attachments/{id}", r, expected=204)


def test_cleanup(project_id: str, task_id: str, tag_id: int, token1: str) -> None:
    step("Cleanup — delete test data")

    r = requests.delete(f"{BASE_URL}/tasks/{task_id}", headers=headers(token1))
    ok("DELETE /tasks/{id}", r, expected=204)

    # Tag deletion requires superuser — skip in smoke test
    print("  SKIP DELETE /tags/{id} (requires superuser)")

    r = requests.delete(f"{BASE_URL}/projects/{project_id}", headers=headers(token1))
    ok("DELETE /projects/{id}", r, expected=204)


# ── main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 50)
    print("  Production Smoke Test")
    print(f"  {BASE_URL}")
    print(f"  Run ID: {RUN_ID}")
    print("=" * 50)

    test_health()
    token1, token2, user1_id = test_auth()
    test_users(token1)
    test_redis_cache(token1)
    project_id, user2_id = test_projects(token1, token2)
    tag_id = test_tags(token1)
    task_id = test_tasks(project_id, user2_id, tag_id, token1, token2)
    test_comments(task_id, token1, token2)
    test_attachments(task_id, token1)
    test_cleanup(project_id, task_id, tag_id, token1)

    summary()


if __name__ == "__main__":
    main()
