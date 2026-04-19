"""
SQS service — publish messages to a queue.

Why SQS instead of calling SES directly from the API endpoint?

  If the API called SES synchronously:
  - The HTTP response waits for the email to send (~200-500ms extra latency)
  - If SES is slow or down, the API request fails or times out
  - Spikes in task assignments = spikes in SES calls = possible rate limiting

  With SQS:
  - API publishes a message and returns immediately (~5ms)
  - Email sending is decoupled — the worker retries independently
  - SQS absorbs traffic spikes, worker processes at its own pace
  - If SES is down, messages stay in the queue until SES recovers
"""

import asyncio
import json
import uuid
from datetime import datetime
from functools import lru_cache

import boto3
from botocore.config import Config

from app.core.config import settings


@lru_cache(maxsize=1)
def _sqs_client():
    return boto3.client(
        "sqs",
        region_name=settings.SQS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )


def _publish(message: dict) -> str:
    response = _sqs_client().send_message(
        QueueUrl=settings.SQS_QUEUE_URL,
        MessageBody=json.dumps(message),
        MessageGroupId="notifications",        # required for FIFO queues
        MessageDeduplicationId=str(uuid.uuid4()),
    )
    return response["MessageId"]


async def publish_task_assigned(
    task_id: str,
    task_title: str,
    project_name: str,
    assignee_email: str,
    assignee_name: str,
    assigner_name: str,
) -> str:
    """Publish a task.assigned event. Returns SQS message ID."""
    message = {
        "event": "task.assigned",
        "task_id": task_id,
        "task_title": task_title,
        "project_name": project_name,
        "assignee_email": assignee_email,
        "assignee_name": assignee_name or assignee_email,
        "assigner_name": assigner_name,
        "published_at": datetime.utcnow().isoformat(),
    }
    return await asyncio.to_thread(_publish, message)
