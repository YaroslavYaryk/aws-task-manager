"""
End-to-end S3 integration test.

What this script does:
  1. Register a test user (or login if already exists)
  2. Create a project (required before creating a task)
  3. Create a task inside that project
  4. Request a presigned S3 upload URL from the API
  5. Upload a test file directly to S3 using that URL
  6. Register the attachment in the DB via the API
  7. List attachments and verify download URL works
  8. Delete the attachment (removes from S3 + DB)

Run from the project root while `make up` is running:
  pip install requests python-dotenv
  python3 test_s3_integration.py
"""

import os
import sys

import urllib.request

import requests
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "http://localhost:8000/api/v1"

TEST_EMAIL = "s3test@example.com"
TEST_PASSWORD = "TestPass123!"
TEST_USERNAME = "s3testuser"

TEST_FILE_CONTENT = b"Hello from the S3 integration test. This file was uploaded via a presigned URL."
TEST_FILENAME = "test_upload.txt"
TEST_CONTENT_TYPE = "text/plain"


# ── helpers ──────────────────────────────────────────────────────────────────

def ok(label: str, response: requests.Response) -> dict:
    if not response.ok:
        print(f"  FAIL {label}: {response.status_code} — {response.text}")
        sys.exit(1)
    data = response.json() if response.content else {}
    print(f"  OK   {label}")
    return data


def step(n: int, title: str):
    print(f"\nStep {n}: {title}")


# ── steps ────────────────────────────────────────────────────────────────────

def register_or_login() -> str:
    step(1, "Register or login")

    r = requests.post(f"{BASE_URL}/auth/register", json={
        "email": TEST_EMAIL,
        "password": TEST_PASSWORD,
        "username": TEST_USERNAME,
    })

    if r.status_code == 400 and "already" in r.text:
        print("  User already exists — logging in instead")
    elif r.ok:
        print("  OK   register")
    else:
        print(f"  FAIL register: {r.status_code} — {r.text}")
        sys.exit(1)

    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": TEST_EMAIL,
        "password": TEST_PASSWORD,
    })
    data = ok("login", r)
    token = data["access_token"]
    print(f"  Token: {token[:30]}...")
    return token


def create_project(headers: dict) -> str:
    step(2, "Create a project")
    r = requests.post(f"{BASE_URL}/projects/", json={
        "name": "S3 Test Project",
        "description": "Created by the S3 integration test script",
    }, headers=headers)
    data = ok("create project", r)
    project_id = data["id"]
    print(f"  Project ID: {project_id}")
    return project_id


def create_task(project_id: str, headers: dict) -> str:
    step(3, "Create a task")
    r = requests.post(f"{BASE_URL}/projects/{project_id}/tasks", json={
        "title": "S3 attachment test task",
        "description": "We will attach a file to this task",
        "priority": "medium",
        "status": "todo",
    }, headers=headers)
    data = ok("create task", r)
    task_id = data["id"]
    print(f"  Task ID: {task_id}")
    return task_id


def get_upload_url(task_id: str, headers: dict) -> tuple[str, str]:
    step(4, "Get presigned S3 upload URL")
    r = requests.post(
        f"{BASE_URL}/tasks/{task_id}/attachments/upload-url",
        json={
            "filename": TEST_FILENAME,
            "content_type": TEST_CONTENT_TYPE,
            "size_bytes": len(TEST_FILE_CONTENT),
        },
        headers=headers,
    )
    data = ok("get upload URL", r)
    upload_url = data["upload_url"]
    s3_key = data["s3_key"]
    print(f"  S3 key:    {s3_key}")
    print(f"  URL start: {upload_url[:80]}...")
    return upload_url, s3_key


def upload_to_s3(upload_url: str) -> None:
    step(5, "Upload file directly to S3 using presigned URL")
    # Use urllib instead of requests — requests re-encodes the URL query params
    # which breaks the presigned signature. urllib sends the URL as-is.
    req = urllib.request.Request(upload_url, data=TEST_FILE_CONTENT, method="PUT")
    try:
        with urllib.request.urlopen(req) as resp:
            print(f"  OK   uploaded {len(TEST_FILE_CONTENT)} bytes directly to S3")
            print(f"  S3 response status: {resp.status}")
    except urllib.request.HTTPError as e:
        print(f"  FAIL S3 upload: {e.code} — {e.read().decode()}")
        sys.exit(1)


def register_attachment(task_id: str, s3_key: str, headers: dict) -> str:
    step(6, "Register attachment in the database")
    r = requests.post(
        f"{BASE_URL}/tasks/{task_id}/attachments",
        json={
            "s3_key": s3_key,
            "filename": TEST_FILENAME,
            "content_type": TEST_CONTENT_TYPE,
            "size_bytes": len(TEST_FILE_CONTENT),
        },
        headers=headers,
    )
    data = ok("register attachment", r)
    attachment_id = data["id"]
    download_url = data.get("download_url", "")
    print(f"  Attachment ID:   {attachment_id}")
    print(f"  Download URL:    {download_url[:80]}...")
    return attachment_id


def list_and_verify(task_id: str, attachment_id: str, headers: dict) -> None:
    step(7, "List attachments and verify download URL")
    r = requests.get(f"{BASE_URL}/tasks/{task_id}/attachments", headers=headers)
    data = ok("list attachments", r)

    ids = [a["id"] for a in data]
    if attachment_id not in ids:
        print(f"  FAIL our attachment {attachment_id} not in list")
        sys.exit(1)
    print(f"  Found {len(data)} attachment(s) on task")

    our = next(a for a in data if a["id"] == attachment_id)
    download_url = our.get("download_url", "")
    r2 = requests.get(download_url)
    if not r2.ok:
        print(f"  FAIL download: {r2.status_code}")
        sys.exit(1)
    if r2.content != TEST_FILE_CONTENT:
        print(f"  FAIL content mismatch: got {r2.content!r}")
        sys.exit(1)
    print(f"  Downloaded and verified file content matches original")


def delete_attachment(attachment_id: str, headers: dict) -> None:
    step(8, "Delete attachment (removes from S3 + DB)")
    r = requests.delete(f"{BASE_URL}/attachments/{attachment_id}", headers=headers)
    if r.status_code != 204:
        print(f"  FAIL delete: {r.status_code} — {r.text}")
        sys.exit(1)
    print(f"  OK   attachment deleted from S3 and database")


def verify_aws_env() -> None:
    missing = [v for v in ("AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_S3_BUCKET") if not os.getenv(v)]
    if missing:
        print(f"Missing environment variables: {', '.join(missing)}")
        print("Add them to your .env file and retry.")
        sys.exit(1)


# ── main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("S3 Integration Test")
    print(f"API:    {BASE_URL}")
    print(f"Bucket: {os.getenv('AWS_S3_BUCKET')}")
    print(f"Region: {os.getenv('AWS_REGION')}")
    print("=" * 60)

    verify_aws_env()

    token = register_or_login()
    headers = {"Authorization": f"Bearer {token}"}

    project_id = create_project(headers)
    task_id = create_task(project_id, headers)
    upload_url, s3_key = get_upload_url(task_id, headers)
    upload_to_s3(upload_url)
    attachment_id = register_attachment(task_id, s3_key, headers)
    list_and_verify(task_id, attachment_id, headers)
    delete_attachment(attachment_id, headers)

    print("\n" + "=" * 60)
    print("All steps passed. S3 integration is working correctly.")
    print("=" * 60)


if __name__ == "__main__":
    main()
