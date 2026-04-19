"""
S3 service — presigned URL generation and object deletion.

Why presigned URLs?
  Files never pass through FastAPI. The client uploads/downloads directly
  to S3 using a time-limited signed URL. This means:
  - No file bytes in server memory
  - No request size limits on your API
  - S3 handles bandwidth and transfer costs directly

boto3 calls are synchronous (blocking). We wrap them with asyncio.to_thread
so they don't block the event loop — same pattern as any sync I/O in async code.
"""

import asyncio
import uuid
from functools import lru_cache

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import settings


@lru_cache(maxsize=1)
def _s3_client():
    """Single boto3 client, reused across requests.

    Credentials are passed explicitly only when set (local dev with IAM user).
    When empty (production ECS), boto3 falls back to the task role via the
    instance metadata endpoint automatically.
    """
    return boto3.client(
        "s3",
        region_name=settings.AWS_REGION,
        endpoint_url=f"https://s3.{settings.AWS_REGION}.amazonaws.com",
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
        config=Config(signature_version="s3v4"),
    )


def _generate_upload_url(s3_key: str, expires: int) -> str:
    # ContentType intentionally excluded from Params — including it adds
    # content-type to the signed headers, requiring the client to send an
    # exact header match. Omitting it means only `host` is signed, so any
    # Content-Type the client sends is accepted.
    return _s3_client().generate_presigned_url(
        "put_object",
        Params={
            "Bucket": settings.AWS_S3_BUCKET,
            "Key": s3_key,
        },
        ExpiresIn=expires,
    )


def _generate_download_url(s3_key: str, expires: int) -> str:
    return _s3_client().generate_presigned_url(
        "get_object",
        Params={"Bucket": settings.AWS_S3_BUCKET, "Key": s3_key},
        ExpiresIn=expires,
    )


def _delete_object(s3_key: str) -> None:
    _s3_client().delete_object(Bucket=settings.AWS_S3_BUCKET, Key=s3_key)


async def presigned_upload_url(
    task_id: uuid.UUID,
    filename: str,
    content_type: str,
    expires: int = 300,
) -> tuple[str, str]:
    """
    Return (s3_key, presigned_put_url).

    The key embeds task_id so objects are organized per-task in the bucket:
      attachments/{task_id}/{unique_id}/{filename}
    """
    s3_key = f"attachments/{task_id}/{uuid.uuid4()}/{filename}"
    url = await asyncio.to_thread(_generate_upload_url, s3_key, expires)
    return s3_key, url


async def presigned_download_url(s3_key: str, expires: int = 3600) -> str:
    return await asyncio.to_thread(_generate_download_url, s3_key, expires)


async def delete_object(s3_key: str) -> None:
    await asyncio.to_thread(_delete_object, s3_key)


def object_exists(s3_key: str) -> bool:
    """Synchronous head_object check — used in endpoint before registering attachment."""
    try:
        _s3_client().head_object(Bucket=settings.AWS_S3_BUCKET, Key=s3_key)
        return True
    except ClientError:
        return False
