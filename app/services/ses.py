"""
SES service — send transactional emails.

Called by the worker process, not the API. The API only publishes to SQS.

SES sandbox mode restriction: can only send TO verified email addresses.
After production access is granted, any recipient is allowed.
"""

from functools import lru_cache

import boto3
from botocore.config import Config

from app.core.config import settings


@lru_cache(maxsize=1)
def _ses_client():
    return boto3.client(
        "ses",
        region_name=settings.SES_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )


def send_task_assigned_email(
    assignee_email: str,
    assignee_name: str,
    assigner_name: str,
    task_title: str,
    project_name: str,
    task_id: str,
) -> str:
    """Send 'task assigned' email. Returns SES message ID."""
    subject = f"You've been assigned a task: {task_title}"

    body_text = f"""Hi {assignee_name},

{assigner_name} assigned you a task in {project_name}.

Task: {task_title}

Log in to view and update this task.

---
TaskManager — you received this email because you are a member of {project_name}.
"""

    body_html = f"""<html>
<body style="font-family: Arial, sans-serif; max-width: 600px; margin: 0 auto; padding: 20px;">
  <h2 style="color: #333;">New task assigned to you</h2>
  <p>Hi <strong>{assignee_name}</strong>,</p>
  <p><strong>{assigner_name}</strong> assigned you a task in <strong>{project_name}</strong>.</p>

  <div style="background: #f5f5f5; border-left: 4px solid #0066cc; padding: 15px; margin: 20px 0;">
    <p style="margin: 0; font-size: 16px;"><strong>{task_title}</strong></p>
    <p style="margin: 5px 0 0 0; color: #666; font-size: 14px;">Project: {project_name}</p>
  </div>

  <p style="color: #999; font-size: 12px; margin-top: 30px;">
    You received this email because you are a member of {project_name}.
  </p>
</body>
</html>"""

    response = _ses_client().send_email(
        Source=settings.SES_FROM_EMAIL,
        Destination={"ToAddresses": [assignee_email]},
        Message={
            "Subject": {"Data": subject, "Charset": "UTF-8"},
            "Body": {
                "Text": {"Data": body_text, "Charset": "UTF-8"},
                "Html": {"Data": body_html, "Charset": "UTF-8"},
            },
        },
    )
    return response["MessageId"]
