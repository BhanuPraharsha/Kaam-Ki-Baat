"""Shared helpers for the Lambda handlers: DynamoDB table, JSON responses, job keys."""

from __future__ import annotations

import json
import os
import re
import time
from decimal import Decimal

import boto3

JOB_TTL_SECONDS = 7 * 24 * 3600
UUID_RE = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$")

_table = None


def table():
    global _table
    if _table is None:
        _table = boto3.resource("dynamodb").Table(os.environ["TABLE_NAME"])
    return _table


def job_pk(job_id: str) -> str:
    return f"JOB#{job_id}"


def expires_at() -> int:
    return int(time.time()) + JOB_TTL_SECONDS


def to_dynamo(value):
    """Plain JSON-able value -> DynamoDB-safe value (floats become Decimal, empty strings are kept)."""
    return json.loads(json.dumps(value, ensure_ascii=False), parse_float=Decimal)


def from_dynamo(value):
    """DynamoDB value -> plain JSON-able value (Decimal -> int/float)."""
    if isinstance(value, list):
        return [from_dynamo(v) for v in value]
    if isinstance(value, dict):
        return {k: from_dynamo(v) for k, v in value.items()}
    if isinstance(value, Decimal):
        return int(value) if value == value.to_integral_value() else float(value)
    return value


def load_job(job_id: str) -> tuple[dict | None, list[dict]]:
    """(META item, NOTICE items in order) as plain JSON values. META is None if the job does not exist."""
    from boto3.dynamodb.conditions import Key

    items, kwargs = [], {"KeyConditionExpression": Key("PK").eq(job_pk(job_id))}
    while True:
        page = table().query(**kwargs)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]
    meta = next((from_dynamo(i) for i in items if i["SK"] == "META"), None)
    notices = sorted((from_dynamo(i) for i in items if i["SK"].startswith("NOTICE#")), key=lambda i: i["SK"])
    return meta, notices


def response(status: int, body: dict) -> dict:
    return {
        "statusCode": status,
        "headers": {"Content-Type": "application/json; charset=utf-8", "Cache-Control": "no-store"},
        "body": json.dumps(body, ensure_ascii=False),
    }
