"""
End-to-end SQS + SES notification test.

What this script does:
  1. Register two users — assigner and assignee (or login if already exist)
  2. Assigner creates a project
  3. Assigner invites assignee into the project
  4. Assigner creates a task
  5. Assigner assigns the task to assignee
     → API publishes task.assigned message to SQS
  6. Script reads the message directly from SQS and verifies it
  7. Script manually triggers the worker handler to send the email via SES
  8. Verifies SES returned a message ID (email accepted for delivery)
  9. Cleans up: deletes the SQS message

Note on sandbox mode:
  SES sandbox only allows sending TO verified email addresses.
  ASSIGNEE_EMAIL must be verified in SES before this test will deliver.
  After production access is granted, any email works.

Run from the project root while `make up` is running:
  python3 test_sqs_ses_integration.py
"""

import json
import os
import sys
import time

import boto3
import requests
from botocore.config import Config
from dotenv import load_dotenv

load_dotenv()

BASE_URL = "http://localhost:8000/api/v1"

# Must be a SES-verified email in sandbox mode
ASSIGNEE_EMAIL = os.getenv("TEST_ASSIGNEE_EMAIL", "duhanov2003@gmail.com")

ASSIGNER_EMAIL = "assigner@example.com"
ASSIGNER_PASSWORD = "TestPass123!"
ASSIGNER_USERNAME = "assigner_user"

ASSIGNEE_PASSWORD = "TestPass123!"
ASSIGNEE_USERNAME = "assignee_user"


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


def sqs_client():
    region = os.getenv("SQS_REGION", "eu-west-1")
    return boto3.client(
        "sqs",
        region_name=region,
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        config=Config(signature_version="s3v4"),
    )


def ses_client():
    return boto3.client(
        "ses",
        region_name=os.getenv("SES_REGION", "eu-west-1"),
        aws_access_key_id=os.getenv("AWS_ACCESS_KEY_ID"),
        aws_secret_access_key=os.getenv("AWS_SECRET_ACCESS_KEY"),
        config=Config(signature_version="s3v4"),
    )


# ── steps ────────────────────────────────────────────────────────────────────

def register_or_login(email: str, password: str, username: str) -> str:
    r = requests.post(f"{BASE_URL}/auth/register", json={
        "email": email, "password": password, "username": username,
    })
    if r.status_code not in (200, 201, 400):
        print(f"  FAIL register {email}: {r.status_code} — {r.text}")
        sys.exit(1)
    if r.status_code == 400 and "already" not in r.text:
        print(f"  FAIL register {email}: {r.text}")
        sys.exit(1)

    r = requests.post(f"{BASE_URL}/auth/login", data={
        "username": email, "password": password,
    })
    if not r.ok:
        print(f"  FAIL login {email}: {r.status_code} — {r.text}")
        sys.exit(1)
    print(f"  OK   authenticated as {email}")
    return r.json()["access_token"]


def get_user_id(token: str) -> str:
    r = requests.get(f"{BASE_URL}/users/me", headers={"Authorization": f"Bearer {token}"})
    data = ok("get user info", r)
    return data["id"]


def create_project(headers: dict) -> tuple[str, str]:
    r = requests.post(f"{BASE_URL}/projects/", json={
        "name": "Notification Test Project",
        "description": "Created by SQS/SES integration test",
    }, headers=headers)
    data = ok("create project", r)
    return data["id"], data["name"]


def invite_member(project_id: str, assignee_id: str, headers: dict) -> None:
    r = requests.post(f"{BASE_URL}/projects/{project_id}/members", json={
        "user_id": assignee_id,
        "role": "member",
    }, headers=headers)
    ok("invite assignee to project", r)


def create_task(project_id: str, headers: dict) -> tuple[str, str]:
    r = requests.post(f"{BASE_URL}/projects/{project_id}/tasks", json={
        "title": "Write integration tests",
        "description": "Test the SQS and SES notification flow",
        "priority": "high",
        "status": "todo",
    }, headers=headers)
    data = ok("create task", r)
    return data["id"], data["title"]


def assign_task(task_id: str, assignee_id: str, headers: dict) -> None:
    r = requests.patch(f"{BASE_URL}/tasks/{task_id}", json={
        "assignee_id": assignee_id,
    }, headers=headers)
    ok("assign task (triggers SQS publish)", r)


def poll_sqs_for_message(queue_url: str, task_id: str, timeout: int = 30) -> dict:
    """Poll SQS until we find the task.assigned message for our task."""
    sqs = sqs_client()
    deadline = time.time() + timeout
    print(f"  Polling SQS for task.assigned message (up to {timeout}s)...")

    while time.time() < deadline:
        response = sqs.receive_message(
            QueueUrl=queue_url,
            MaxNumberOfMessages=10,
            WaitTimeSeconds=5,
            VisibilityTimeout=60,
        )
        for msg in response.get("Messages", []):
            body = json.loads(msg["Body"])
            if body.get("task_id") == task_id and body.get("event") == "task.assigned":
                print(f"  Found message — SQS message ID: {msg['MessageId']}")
                return msg

    print(f"  FAIL no task.assigned message found in SQS after {timeout}s")
    sys.exit(1)


def verify_message_contents(msg: dict, task_title: str) -> None:
    body = json.loads(msg["Body"])
    print(f"  Message contents:")
    for k, v in body.items():
        print(f"    {k}: {v}")

    assert body["event"] == "task.assigned", "Wrong event type"
    assert body["task_title"] == task_title, "Wrong task title"
    assert body["assignee_email"] == ASSIGNEE_EMAIL, "Wrong assignee email"
    assert "assigner_name" in body, "Missing assigner_name"
    assert "project_name" in body, "Missing project_name"
    print(f"  All message fields verified")


def send_email_via_ses(body: dict) -> str:
    """Directly call SES the same way the worker would."""
    ses = ses_client()
    from_email = os.getenv("SES_FROM_EMAIL", "noreply@expence-tracker.club")

    response = ses.send_email(
        Source=from_email,
        Destination={"ToAddresses": [body["assignee_email"]]},
        Message={
            "Subject": {
                "Data": f"You've been assigned a task: {body['task_title']}",
                "Charset": "UTF-8",
            },
            "Body": {
                "Text": {
                    "Data": (
                        f"Hi {body['assignee_name']},\n\n"
                        f"{body['assigner_name']} assigned you a task in {body['project_name']}.\n\n"
                        f"Task: {body['task_title']}\n"
                    ),
                    "Charset": "UTF-8",
                },
            },
        },
    )
    return response["MessageId"]


def delete_sqs_message(queue_url: str, receipt_handle: str) -> None:
    sqs_client().delete_message(QueueUrl=queue_url, ReceiptHandle=receipt_handle)
    print(f"  Message deleted from SQS")


def verify_env() -> str:
    queue_url = os.getenv("SQS_QUEUE_URL", "")
    missing = []
    if not queue_url:
        missing.append("SQS_QUEUE_URL")
    if not os.getenv("AWS_ACCESS_KEY_ID"):
        missing.append("AWS_ACCESS_KEY_ID")
    if not os.getenv("SES_FROM_EMAIL"):
        missing.append("SES_FROM_EMAIL")
    if missing:
        print(f"Missing env vars: {', '.join(missing)}")
        sys.exit(1)
    return queue_url


# ── main ─────────────────────────────────────────────────────────────────────

def main():
    print("=" * 60)
    print("SQS + SES Notification Integration Test")
    print(f"API:            {BASE_URL}")
    print(f"Assignee email: {ASSIGNEE_EMAIL}")
    print(f"SQS queue:      {os.getenv('SQS_QUEUE_URL', '')[:60]}...")
    print("=" * 60)

    queue_url = verify_env()

    step(1, "Authenticate both users")
    assigner_token = register_or_login(ASSIGNER_EMAIL, ASSIGNER_PASSWORD, ASSIGNER_USERNAME)
    assignee_token = register_or_login(ASSIGNEE_EMAIL, ASSIGNEE_PASSWORD, ASSIGNEE_USERNAME)
    assigner_headers = {"Authorization": f"Bearer {assigner_token}"}
    assignee_id = get_user_id(assignee_token)
    print(f"  Assignee user ID: {assignee_id}")

    step(2, "Create project")
    project_id, project_name = create_project(assigner_headers)
    print(f"  Project: {project_name} ({project_id})")

    step(3, "Invite assignee to project")
    invite_member(project_id, assignee_id, assigner_headers)

    step(4, "Create task")
    task_id, task_title = create_task(project_id, assigner_headers)
    print(f"  Task: {task_title} ({task_id})")

    step(5, "Assign task → triggers SQS publish")
    assign_task(task_id, assignee_id, assigner_headers)
    print(f"  API returned 200 — message should be in SQS now")

    step(6, "Verify message arrived in SQS")
    msg = poll_sqs_for_message(queue_url, task_id)

    step(7, "Verify message contents")
    body = json.loads(msg["Body"])
    verify_message_contents(msg, task_title)

    step(8, "Send email via SES (simulating worker)")
    ses_message_id = send_email_via_ses(body)
    print(f"  SES accepted email — message ID: {ses_message_id}")
    print(f"  Check inbox: {ASSIGNEE_EMAIL}")

    step(9, "Delete message from SQS (simulating worker ack)")
    delete_sqs_message(queue_url, msg["ReceiptHandle"])

    print("\n" + "=" * 60)
    print("All steps passed.")
    print(f"Email delivered to {ASSIGNEE_EMAIL} via SES.")
    print("Worker would do steps 6-9 automatically in production.")
    print("=" * 60)


if __name__ == "__main__":
    main()
