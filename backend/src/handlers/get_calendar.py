"""GET /jobs/{jobId}/calendar.ics[?n=<notice index>][&lang=hi] -> text/calendar

Without `n`: every notice that is still ahead (dated, not over, not cancelled). With `n`: just that notice.
"""

from __future__ import annotations

from datetime import datetime

from kkb.ics import to_ics, upcoming
from kkb.models import Notice

from .common import UUID_RE, load_job, response


def handler(event, context):
    job_id = (event.get("pathParameters") or {}).get("jobId", "")
    query = event.get("queryStringParameters") or {}
    lang = "hi" if query.get("lang") == "hi" else "en"
    if not UUID_RE.match(job_id):
        return response(400, {"error": "bad job id"})

    meta, items = load_job(job_id)
    if not meta or meta.get("status") != "DONE":
        return response(404, {"error": "job not found or not finished"})
    notices = [Notice.from_dict(i) for i in items]

    if "n" in query:
        try:
            picked = [int(query["n"])]
        except ValueError:
            return response(400, {"error": "n must be a number"})
        if not 0 <= picked[0] < len(notices) or (notices[picked[0]].start or notices[picked[0]].end) is None:
            return response(404, {"error": "no dated notice with that number"})
        filename = f"kaam-ki-baat-{picked[0] + 1}.ics"
    else:
        picked = upcoming(notices, datetime.fromisoformat(meta["as_of"]))
        filename = "kaam-ki-baat.ics"

    body = to_ics([(f"{job_id}-{i}@kaamkibaat", notices[i]) for i in picked], lang=lang)
    return {
        "statusCode": 200,
        "headers": {
            "Content-Type": "text/calendar; charset=utf-8",
            "Content-Disposition": f'inline; filename="{filename}"',
            "Cache-Control": "no-store",
        },
        "body": body,
    }
