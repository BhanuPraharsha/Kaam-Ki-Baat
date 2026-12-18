"""S3 ObjectCreated (uploads/<jobId>/<file>) -> run the kkb pipeline -> store digest + notices in DynamoDB.

Failures are written to the job as FAILED (never raised), so Lambda does not retry a bad export.
"""

from __future__ import annotations

import logging
import time
import urllib.parse

import boto3

from concurrent.futures import ThreadPoolExecutor

from kkb.extractor import make_provider
from kkb.pipeline import run
from kkb.voice import speech_text, synthesize

from .common import job_pk, table, to_dynamo

log = logging.getLogger()
log.setLevel(logging.INFO)
_s3 = boto3.client("s3")


def _set_status(job_id: str, status: str, **fields) -> None:
    names = {"#s": "status"}
    values = {":s": status}
    sets = ["#s = :s"]
    for i, (k, v) in enumerate(fields.items()):
        names[f"#f{i}"] = k
        values[f":f{i}"] = to_dynamo(v)
        sets.append(f"#f{i} = :f{i}")
    table().update_item(
        Key={"PK": job_pk(job_id), "SK": "META"},
        UpdateExpression="SET " + ", ".join(sets),
        ExpressionAttributeNames=names,
        ExpressionAttributeValues=values,
    )


def _progress(job_id: str):
    last = [0.0]

    def report(stage: str, **info) -> None:
        now = time.monotonic()
        if stage == "extracting" and info.get("chunks_done") not in (0, info.get("chunks_total")) and now - last[0] < 1:
            return  # throttle chunk updates to ~1/s
        last[0] = now
        _set_status(job_id, "PROCESSING", progress={"stage": stage, **info})

    return report


def _make_audio(bucket: str, job_id: str, digest) -> dict:
    """Hindi + English MP3s of the digest in S3 (audio/<jobId>/<lang>.mp3). Audio is a bonus: never fails the job."""

    def one(lang: str) -> tuple[str, str] | None:
        try:
            key = f"audio/{job_id}/{lang}.mp3"
            _s3.put_object(Bucket=bucket, Key=key, Body=synthesize(speech_text(digest, lang), lang),
                           ContentType="audio/mpeg")
            return lang, key
        except Exception:  # noqa: BLE001
            log.exception("polly %s failed for job %s", lang, job_id)
            return None

    with ThreadPoolExecutor(max_workers=2) as pool:
        return dict(r for r in pool.map(one, ("hi", "en")) if r)


def process(bucket: str, key: str) -> None:
    parts = key.split("/")
    if len(parts) != 3 or parts[0] != "uploads":
        log.warning("ignoring unexpected key %s", key)
        return
    job_id, filename = parts[1], parts[2]
    meta = table().get_item(Key={"PK": job_pk(job_id), "SK": "META"}).get("Item")
    if not meta or meta.get("status") != "PENDING":
        log.warning("job %s missing or already started; skipping", job_id)
        return

    ttl = int(meta["ttl"])
    t0 = time.monotonic()
    _set_status(job_id, "PROCESSING", progress={"stage": "parsing"})
    try:
        data = _s3.get_object(Bucket=bucket, Key=key)["Body"].read()
        report = _progress(job_id)
        res = run(data, make_provider(), filename=filename, progress=report)
        report("voice")
        audio_keys = _make_audio(bucket, job_id, res.digest)
        result = res.to_dict()
        result["audio_keys"] = audio_keys
        with table().batch_writer() as batch:
            for i, notice in enumerate(result.pop("notices")):
                batch.put_item(Item=to_dynamo({"PK": job_pk(job_id), "SK": f"NOTICE#{i:03d}", "ttl": ttl, **notice}))
        result["stats"]["total_seconds"] = round(time.monotonic() - t0, 1)
        _set_status(job_id, "DONE", **result)
        log.info("job %s done: %s", job_id, result["stats"])
    except Exception as e:  # noqa: BLE001 - report every failure to the user instead of retrying
        log.exception("job %s failed", job_id)
        msg = str(e) if isinstance(e, ValueError) else "Something went wrong while reading this chat. Please try again."
        _set_status(job_id, "FAILED", error=msg)
    finally:
        # The raw chat is only needed for this run; the 1-day lifecycle rule is the backstop.
        try:
            _s3.delete_object(Bucket=bucket, Key=key)
        except Exception:  # noqa: BLE001
            log.warning("could not delete %s", key)


def handler(event, context):
    for record in event.get("Records", []):
        process(record["s3"]["bucket"]["name"], urllib.parse.unquote_plus(record["s3"]["object"]["key"]))
