"""POST /uploads {filename} -> {jobId, upload: {url, fields}, expiresIn}

Creates a PENDING job and a presigned S3 POST that only accepts one .txt/.zip of at most 5 MB.
The browser posts the file straight to S3; the S3 event starts process_export.
"""

from __future__ import annotations

import base64
import json
import os
import re
import uuid
from datetime import datetime, timezone

import boto3
from botocore.config import Config

from .common import expires_at, job_pk, response, table

MAX_BYTES = 5 * 1024 * 1024
URL_TTL = 300  # seconds

_region = os.environ.get("AWS_REGION", "ap-south-1")
# Regional, virtual-hosted endpoint: avoids the global-endpoint redirect that breaks CORS on new buckets.
_s3 = boto3.client(
    "s3",
    region_name=_region,
    endpoint_url=f"https://s3.{_region}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


def _safe_name(filename: str) -> str | None:
    base = os.path.basename(filename or "").strip()
    stem, ext = os.path.splitext(base)
    if ext.lower() not in (".txt", ".zip"):
        return None
    stem = re.sub(r"[^A-Za-z0-9._ -]+", "_", stem)[:80].strip() or "chat"
    return f"{stem}{ext.lower()}"


def handler(event, context):
    raw = event.get("body") or "{}"
    try:
        if event.get("isBase64Encoded"):
            raw = base64.b64decode(raw).decode()
        body = json.loads(raw)
    except (ValueError, UnicodeDecodeError):  # JSONDecodeError and binascii.Error are ValueErrors
        return response(400, {"error": "body must be JSON"})
    if not isinstance(body, dict):
        return response(400, {"error": 'body must be a JSON object: {"filename": "chat.txt"}'})
    name = _safe_name(str(body.get("filename") or ""))
    if not name:
        return response(400, {"error": "upload a WhatsApp export: a .txt or .zip file"})

    job_id = str(uuid.uuid4())
    key = f"uploads/{job_id}/{name}"
    table().put_item(
        Item={
            "PK": job_pk(job_id),
            "SK": "META",
            "status": "PENDING",
            "created_at": datetime.now(timezone.utc).isoformat(),
            "file_name": name,
            "file_key": key,
            "ttl": expires_at(),
        }
    )
    post = _s3.generate_presigned_post(
        Bucket=os.environ["UPLOAD_BUCKET"],
        Key=key,
        Conditions=[["content-length-range", 1, MAX_BYTES]],
        ExpiresIn=URL_TTL,
    )
    return response(201, {"jobId": job_id, "upload": post, "maxBytes": MAX_BYTES, "expiresIn": URL_TTL})
