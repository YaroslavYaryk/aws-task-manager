"""
CloudWatch service — custom metrics and log shipping.

Two features:
  1. put_metric()          — emit custom CloudWatch metrics (counts, latencies)
  2. CloudWatchLogHandler  — ships Python log records to a CloudWatch Logs stream

Why not just the ECS awslogs driver?
  The awslogs driver ships raw stdout to CloudWatch automatically on ECS —
  great for text logs. Custom metrics give you numeric aggregations you can
  alarm on (e.g., "alert if 5xx rate > 5% over 5 minutes"). Both can coexist:
  awslogs for raw logs, this module for structured metrics and log events.

boto3 calls are synchronous. put_metric() offloads to asyncio.to_thread so
it never blocks the event loop. CloudWatchLogHandler buffers records and
flushes in a daemon thread to batch PutLogEvents calls efficiently.
"""

import asyncio
import logging
import threading
import time
from functools import lru_cache
from typing import Literal

import boto3
from botocore.exceptions import ClientError

from app.core.config import settings

Unit = Literal["Count", "Milliseconds", "Seconds", "Bytes", "None"]


@lru_cache(maxsize=1)
def _cw_client():
    return boto3.client(
        "cloudwatch",
        region_name=settings.CLOUDWATCH_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
    )


@lru_cache(maxsize=1)
def _logs_client():
    return boto3.client(
        "logs",
        region_name=settings.CLOUDWATCH_REGION,
        aws_access_key_id=settings.AWS_ACCESS_KEY_ID or None,
        aws_secret_access_key=settings.AWS_SECRET_ACCESS_KEY or None,
    )


def _put_metric(name: str, value: float, unit: Unit, dimensions: dict[str, str]) -> None:
    _cw_client().put_metric_data(
        Namespace=settings.CLOUDWATCH_NAMESPACE,
        MetricData=[
            {
                "MetricName": name,
                "Value": value,
                "Unit": unit,
                "Dimensions": [{"Name": k, "Value": v} for k, v in dimensions.items()],
            }
        ],
    )


async def put_metric(
    name: str,
    value: float = 1.0,
    unit: Unit = "Count",
    dimensions: dict[str, str] | None = None,
) -> None:
    """Emit a custom CloudWatch metric. No-op when CLOUDWATCH_ENABLED is false."""
    if not settings.CLOUDWATCH_ENABLED:
        return
    await asyncio.to_thread(_put_metric, name, value, unit, dimensions or {})


class CloudWatchLogHandler(logging.Handler):
    """
    Ships Python log records to a CloudWatch Logs log stream.

    Records are buffered in-memory and flushed every FLUSH_INTERVAL seconds
    (or immediately when the buffer hits MAX_BATCH_SIZE). Flushing runs in a
    daemon thread so it never blocks the event loop.

    Each container instance writes to its own stream (stream_name includes the
    hostname) to avoid sequence-token conflicts when multiple ECS tasks run
    the same log group.

    CloudWatch Logs requires events ordered by timestamp within a batch.
    The sequence token is tracked and refreshed after each PutLogEvents call.
    If the token drifts out of sync (race or restart), we recover the expected
    token from the exception and re-queue the batch for the next flush.
    """

    MAX_BATCH_SIZE = 100
    FLUSH_INTERVAL = 5  # seconds

    def __init__(self, log_group: str, stream_name: str) -> None:
        super().__init__()
        self.log_group = log_group
        self.stream_name = stream_name
        self._buffer: list[dict] = []
        self._lock = threading.Lock()
        self._sequence_token: str | None = None
        self._ensure_group_and_stream()
        self._start_flush_thread()

    def _ensure_group_and_stream(self) -> None:
        client = _logs_client()
        for call, kwargs in [
            (client.create_log_group, {"logGroupName": self.log_group}),
            (
                client.create_log_stream,
                {"logGroupName": self.log_group, "logStreamName": self.stream_name},
            ),
        ]:
            try:
                call(**kwargs)
            except ClientError as e:
                if e.response["Error"]["Code"] != "ResourceAlreadyExistsException":
                    raise

    def _start_flush_thread(self) -> None:
        t = threading.Thread(target=self._flush_loop, daemon=True)
        t.start()

    def _flush_loop(self) -> None:
        while True:
            time.sleep(self.FLUSH_INTERVAL)
            self._flush()

    def emit(self, record: logging.LogRecord) -> None:
        event = {
            "timestamp": int(record.created * 1000),  # CloudWatch expects ms
            "message": self.format(record),
        }
        with self._lock:
            self._buffer.append(event)
            if len(self._buffer) >= self.MAX_BATCH_SIZE:
                self._flush_locked()

    def _flush(self) -> None:
        with self._lock:
            self._flush_locked()

    def _flush_locked(self) -> None:
        if not self._buffer:
            return
        batch = sorted(self._buffer, key=lambda e: e["timestamp"])
        self._buffer = []
        try:
            kwargs: dict = {
                "logGroupName": self.log_group,
                "logStreamName": self.stream_name,
                "logEvents": batch,
            }
            if self._sequence_token:
                kwargs["sequenceToken"] = self._sequence_token
            response = _logs_client().put_log_events(**kwargs)
            self._sequence_token = response.get("nextSequenceToken")
        except ClientError as e:
            code = e.response["Error"]["Code"]
            if code in ("InvalidSequenceTokenException", "DataAlreadyAcceptedException"):
                # Token drifted — recover and re-queue batch for next flush
                self._sequence_token = e.response["Error"].get("expectedSequenceToken")
                self._buffer = batch + self._buffer
