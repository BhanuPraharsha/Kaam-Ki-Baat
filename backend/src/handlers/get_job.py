"""GET /jobs/{jobId} -> {jobId, status, progress?, error?, stats, digest_en, digest_hi, notices[], audio?}"""

from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone

import boto3
from botocore.config import Config

from .common import UUID_RE, load_job, response

_HIDDEN = {"PK", "SK", "ttl", "file_key", "audio_keys"}
AUDIO_URL_TTL = 6 * 3600
# process_export writes the job at least every couple of minutes (each model call has a 120 s timeout) and its
# Lambda stops after 10 minutes, so a PROCESSING job untouched for longer than this died (timeout or crash).
STALE_PROCESSING = timedelta(minutes=12)
# A PENDING job whose file never arrived: the upload link lives 5 minutes, a queued S3 event at most 5 more.
STALE_PENDING = timedelta(minutes=20)


def _stale(meta: dict, now: datetime | None = None) -> str | None:
    """The FAILED error code for a job that will never finish, or None."""
    now = now or datetime.now(timezone.utc)
    status = meta.get("status")
    try:
        if status == "PROCESSING":
            last = meta.get("updated_at") or meta.get("created_at")
            return "timeout" if now - datetime.fromisoformat(last) > STALE_PROCESSING else None
        if status == "PENDING":
            return "upload_missing" if now - datetime.fromisoformat(meta["created_at"]) > STALE_PENDING else None
    except (KeyError, TypeError, ValueError):
        return None
    return None


_STALE_ERRORS = {
    "timeout": "This chat took too long to read. Try exporting a shorter period of the chat.",
    "upload_missing": "The file never reached us. Please upload it again.",
}

_region = os.environ.get("AWS_REGION", "ap-south-1")
_s3 = boto3.client(
    "s3",
    region_name=_region,
    endpoint_url=f"https://s3.{_region}.amazonaws.com",
    config=Config(signature_version="s3v4", s3={"addressing_style": "virtual"}),
)


def _audio_urls(keys: dict) -> dict:
    return {
        lang: _s3.generate_presigned_url(
            "get_object", Params={"Bucket": os.environ["UPLOAD_BUCKET"], "Key": key}, ExpiresIn=AUDIO_URL_TTL
        )
        for lang, key in (keys or {}).items()
    }


def handler(event, context):
    job_id = (event.get("pathParameters") or {}).get("jobId", "")
    if not UUID_RE.match(job_id):
        return response(400, {"error": "bad job id"})

    meta, notices = load_job(job_id)
    if not meta:
        return response(404, {"error": "job not found (jobs are kept for 7 days)"})
    body = {k: v for k, v in meta.items() if k not in _HIDDEN}
    body["jobId"] = job_id
    code = _stale(meta)
    if code:
        body.update(status="FAILED", error=_STALE_ERRORS[code], error_code=code)
        body.pop("progress", None)
    if body.get("status") == "DONE":
        body["notices"] = [{k: v for k, v in n.items() if k not in _HIDDEN} for n in notices]
        if meta.get("audio_keys"):
            body["audio"] = _audio_urls(meta["audio_keys"])
    return response(200, body)
