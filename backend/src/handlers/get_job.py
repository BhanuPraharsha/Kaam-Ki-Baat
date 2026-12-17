"""GET /jobs/{jobId} -> {jobId, status, progress?, error?, stats, digest_en, digest_hi, notices[]}"""

from __future__ import annotations

from boto3.dynamodb.conditions import Key

from .common import UUID_RE, from_dynamo, job_pk, response, table

_HIDDEN = {"PK", "SK", "ttl", "file_key"}


def handler(event, context):
    job_id = (event.get("pathParameters") or {}).get("jobId", "")
    if not UUID_RE.match(job_id):
        return response(400, {"error": "bad job id"})

    items, kwargs = [], {"KeyConditionExpression": Key("PK").eq(job_pk(job_id))}
    while True:
        page = table().query(**kwargs)
        items += page["Items"]
        if "LastEvaluatedKey" not in page:
            break
        kwargs["ExclusiveStartKey"] = page["LastEvaluatedKey"]

    meta = next((i for i in items if i["SK"] == "META"), None)
    if not meta:
        return response(404, {"error": "job not found (jobs are kept for 7 days)"})
    body = {k: v for k, v in from_dynamo(meta).items() if k not in _HIDDEN}
    body["jobId"] = job_id
    if body.get("status") == "DONE":
        notices = sorted((i for i in items if i["SK"].startswith("NOTICE#")), key=lambda i: i["SK"])
        body["notices"] = [{k: v for k, v in from_dynamo(n).items() if k not in _HIDDEN} for n in notices]
    return response(200, body)
