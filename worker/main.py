"""
Notification worker — polls SQS and sends emails via SES.

Run as a separate process alongside the API:
  python -m worker.main

Why a separate process and not a background task in FastAPI?

  FastAPI background tasks run inside the web process. If the web process
  restarts (deployment, crash), in-flight background tasks are lost.
  A separate worker process has its own lifecycle — it keeps running
  during API deployments and can be scaled independently.

Polling loop:
  - Long polling (WaitTimeSeconds=20): SQS holds the connection open for
    up to 20 seconds if the queue is empty. This reduces API calls and
    cost vs short polling (immediate return when empty).
  - VisibilityTimeout=30: after receiving a message, SQS hides it from
    other consumers for 30 seconds. If the worker crashes before deleting
    the message, SQS re-delivers it after 30 seconds.
  - After MaxReceiveCount (set on queue) failed deliveries, SQS moves the
    message to the dead-letter queue (DLQ) for manual inspection.
"""

import json
import logging
import time

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import settings
from app.services.ses import send_task_assigned_email

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
)
log = logging.getLogger(__name__)


def _sqs_client():
    return boto3.client(
        "sqs",
        region_name=settings.SQS_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )


def handle_message(body: dict) -> None:
    event = body.get("event")

    if event == "task.assigned":
        log.info(
            "Sending task.assigned email to %s for task '%s'",
            body["assignee_email"],
            body["task_title"],
        )
        message_id = send_task_assigned_email(
            assignee_email=body["assignee_email"],
            assignee_name=body["assignee_name"],
            assigner_name=body["assigner_name"],
            task_title=body["task_title"],
            project_name=body["project_name"],
            task_id=body["task_id"],
        )
        log.info("Email sent — SES message ID: %s", message_id)
    else:
        log.warning("Unknown event type: %s — skipping", event)


def poll_forever() -> None:
    sqs = _sqs_client()
    log.info("Worker started — polling queue: %s", settings.SQS_QUEUE_URL)

    while True:
        try:
            response = sqs.receive_message(
                QueueUrl=settings.SQS_QUEUE_URL,
                MaxNumberOfMessages=10,     # process up to 10 at once
                WaitTimeSeconds=20,         # long polling — wait up to 20s if queue is empty
                VisibilityTimeout=30,       # hide message for 30s while processing
            )

            messages = response.get("Messages", [])
            if not messages:
                continue  # queue was empty, loop immediately (long poll already waited)

            for msg in messages:
                receipt_handle = msg["ReceiptHandle"]
                try:
                    body = json.loads(msg["Body"])
                    handle_message(body)

                    # Delete only after successful processing
                    sqs.delete_message(
                        QueueUrl=settings.SQS_QUEUE_URL,
                        ReceiptHandle=receipt_handle,
                    )
                    log.info("Message deleted from queue")

                except Exception as e:
                    # Don't delete — SQS will re-deliver after VisibilityTimeout
                    # After MaxReceiveCount retries, it goes to the DLQ
                    log.error("Failed to process message: %s", e, exc_info=True)

        except ClientError as e:
            log.error("SQS error: %s — retrying in 5s", e)
            time.sleep(5)
        except KeyboardInterrupt:
            log.info("Worker stopped")
            break


if __name__ == "__main__":
    poll_forever()
