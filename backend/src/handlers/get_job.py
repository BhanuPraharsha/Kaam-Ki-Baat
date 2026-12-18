"""GET /jobs/{jobId} -> {jobId, status, progress?, error?, stats, digest_en, digest_hi, notices[], audio?}"""

from __future__ import annotations

import os

import boto3
from botocore.config import Config

from .common import UUID_RE, load_job, response

_HIDDEN = {"PK", "SK", "ttl", "file_key", "audio_keys"}
AUDIO_URL_TTL = 6 * 3600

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
    if body.get("status") == "DONE":
        body["notices"] = [{k: v for k, v in n.items() if k not in _HIDDEN} for n in notices]
        if meta.get("audio_keys"):
            body["audio"] = _audio_urls(meta["audio_keys"])
    return response(200, body)
