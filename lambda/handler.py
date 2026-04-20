"""
SQS → Lambda worker.

Replaces the polling loop in worker/main.py.
SQS triggers this function automatically when messages arrive —
no always-on container needed.

Batch behaviour:
  - Lambda receives up to 10 messages per invocation (configured on the trigger).
  - If this function raises an exception, the entire batch is retried.
  - To avoid retrying successfully processed messages on partial failure,
    return failed message IDs in batchItemFailures so SQS only retries those.
"""

import json
import logging

from app.services.ses import send_task_assigned_email

log = logging.getLogger(__name__)
log.setLevel(logging.INFO)


def _handle_message(body: dict) -> None:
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


def handler(event: dict, context) -> dict:
    """Lambda entrypoint. Returns batchItemFailures for partial batch failure reporting."""
    failed = []

    for record in event.get("Records", []):
        message_id = record["messageId"]
        try:
            body = json.loads(record["body"])
            _handle_message(body)
        except Exception as exc:
            log.error("Failed to process message %s: %s", message_id, exc, exc_info=True)
            failed.append({"itemIdentifier": message_id})

    return {"batchItemFailures": failed}
