"""Smoke test of the deployed API: error paths, limits, CORS and one full run. Standard library only.

Usage (from any folder):  python scripts/smoke_test.py <API_URL> [--origin https://your-site.amplifyapp.com]

What it checks (PASS/FAIL per line, exit code 1 if anything failed):
  - CORS preflight for POST /uploads answers with Access-Control-Allow-Origin
  - POST /uploads: bad JSON, a JSON list, a .jpg name -> 400
  - GET /jobs/{id}: malformed id -> 400, unknown id -> 404 (same for calendar.ics)
  - S3 refuses a file over 5 MB (the presigned POST's content-length-range)
  - a .txt that is not a WhatsApp export -> FAILED, error_code not_whatsapp (no model call)
  - a broken .zip -> FAILED, error_code bad_zip (no model call)
  - the sample chat, zipped -> DONE with notices and a digest (this one calls Bedrock + Polly once, ~20-60 s)
  - calendar.ics: ?n= missing number / bad / out of range -> 400 / 404; a dated notice and the whole list -> 200

Each run leaves a few small jobs in DynamoDB; they expire after 7 days. The over-5 MB job stays PENDING (its
file never arrives) and GET /jobs reports it FAILED after 20 minutes.
"""

from __future__ import annotations

import argparse
import io
import json
import sys
import time
import urllib.error
import urllib.request
import uuid
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
results: list[tuple[bool, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((ok, name))
    print(f"{'PASS' if ok else 'FAIL'}  {name}{f'  ({detail})' if detail and not ok else ''}")
    return ok


def call(url: str, data: bytes | None = None, headers: dict | None = None, method: str | None = None):
    """(status, headers, body bytes) without raising on HTTP errors."""
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, dict(r.headers), r.read()
    except urllib.error.HTTPError as e:
        return e.code, dict(e.headers), e.read()
    except (urllib.error.URLError, TimeoutError, ConnectionError) as e:  # no answer at all: wrong URL, offline
        return 0, {}, str(e).encode()


def as_json(body: bytes):
    try:
        return json.loads(body)
    except ValueError:
        return None


def multipart(fields: dict, filename: str, content: bytes) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode()
                 + content + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def upload(api: str, filename: str, content: bytes) -> tuple[str | None, int]:
    """Create a job and POST the file to S3. Returns (job id, S3 HTTP status)."""
    status, _, body = call(f"{api}/uploads", json.dumps({"filename": filename}).encode(),
                           {"content-type": "application/json"}, "POST")
    up = as_json(body) or {}
    if status != 201 or "jobId" not in up:
        check(False, f"POST /uploads {filename}", f"HTTP {status} {body[:200]!r}")
        return None, 0
    data, ctype = multipart(up["upload"]["fields"], filename, content)
    s3_status, _, s3_body = call(up["upload"]["url"], data, {"content-type": ctype}, "POST")
    if s3_status >= 300:
        print(f"      S3 said: {s3_body[:160]!r}")
    return up["jobId"], s3_status


def wait(api: str, job: str, limit: float = 600) -> dict:
    t0 = time.monotonic()
    while True:
        _, _, body = call(f"{api}/jobs/{job}")
        j = as_json(body) or {}
        if j.get("status") in ("DONE", "FAILED") or time.monotonic() - t0 > limit:
            print(f"      job {job[:8]}: {j.get('status')} after {time.monotonic() - t0:.0f} s"
                  + (f" - {j.get('error_code')}: {j.get('error')}" if j.get("status") == "FAILED" else ""))
            return j
        time.sleep(3)


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("api")
    ap.add_argument("--origin", default="https://example.amplifyapp.com", help="Origin header for the CORS check")
    ap.add_argument("--skip-full-run", action="store_true", help="skip the one run that calls Bedrock and Polly")
    args = ap.parse_args()
    api = args.api.rstrip("/")
    print(f"API {api}\n")

    # ---- CORS
    status, h, _ = call(f"{api}/uploads", None, {"Origin": args.origin, "Access-Control-Request-Method": "POST",
                                                  "Access-Control-Request-Headers": "content-type"}, "OPTIONS")
    h = {k.lower(): v for k, v in h.items()}
    allow = h.get("access-control-allow-origin", "")
    check(status in (200, 204) and allow in ("*", args.origin), "CORS preflight POST /uploads",
          f"HTTP {status}, allow-origin {allow!r}")
    check("content-type" in h.get("access-control-allow-headers", "").lower(), "CORS allows the content-type header",
          repr(h.get("access-control-allow-headers")))

    # ---- input validation
    for name, body in [("bad JSON", b"{not json"), ("JSON list", b"[]"), ("wrong file type", b'{"filename": "photo.jpg"}'),
                       ("no filename", b"{}")]:
        status, _, resp = call(f"{api}/uploads", body, {"content-type": "application/json"}, "POST")
        check(status == 400 and bool((as_json(resp) or {}).get("error")), f"POST /uploads {name} -> 400", f"HTTP {status}")
    unknown = str(uuid.uuid4())
    for path, want in [("/jobs/not-a-job", 400), (f"/jobs/{unknown}", 404), ("/jobs/not-a-job/calendar.ics", 400),
                       (f"/jobs/{unknown}/calendar.ics", 404)]:
        status, _, _ = call(f"{api}{path}")
        check(status == want, f"GET {path.replace(unknown, '<unknown uuid>')} -> {want}", f"HTTP {status}")

    # ---- S3 size limit (5 MB)
    job, s3_status = upload(api, "too-big.txt", b"x" * (5 * 1024 * 1024 + 1))
    if job:
        check(s3_status == 400, "S3 rejects a file over 5 MB", f"HTTP {s3_status}")

    # ---- readable failures (no model call)
    job, s3_status = upload(api, "notes.txt", b"Dear diary,\nnothing happened today.\nThe end.\n")
    if job and check(s3_status == 204, "S3 accepts a small .txt", f"HTTP {s3_status}"):
        j = wait(api, job, 120)
        check(j.get("status") == "FAILED" and j.get("error_code") == "not_whatsapp" and bool(j.get("error")),
              "non-WhatsApp .txt -> FAILED not_whatsapp", f"{j.get('status')} {j.get('error_code')}")
    job, s3_status = upload(api, "broken.zip", b"PK\x03\x04 this is not really a zip")
    if job and s3_status == 204:
        j = wait(api, job, 120)
        check(j.get("status") == "FAILED" and j.get("error_code") == "bad_zip", "broken .zip -> FAILED bad_zip",
              f"{j.get('status')} {j.get('error_code')}")

    # ---- one full run on the zipped sample
    if not args.skip_full_run:
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
            zf.writestr("WhatsApp Chat with Society.txt", (ROOT / "data/samples/society_dec.txt").read_bytes())
        job, s3_status = upload(api, "WhatsApp Chat with Society.zip", buf.getvalue())
        if job and s3_status == 204:
            j = wait(api, job)
            done = check(j.get("status") == "DONE" and bool(j.get("notices")) and bool(j.get("digest_en")),
                         "zipped sample -> DONE with notices and digest", f"{j.get('status')} {j.get('error')}")
            if done:
                print(f"      {j['stats'].get('messages')} messages -> {j['stats'].get('notices')} notices, "
                      f"{j['stats'].get('in_digest')} in digest, {j['stats'].get('total_seconds')} s, "
                      f"failed model parts {j['stats'].get('llm_failed_chunks', 0)}, audio {sorted(j.get('audio') or {})}")
                cal = f"{api}/jobs/{job}/calendar.ics"
                for q, want in [("?n=", 400), ("?n=abc", 400), ("?n=-1", 404), ("?n=9999", 404)]:
                    status, _, _ = call(cal + q)
                    check(status == want, f"calendar.ics{q} -> {want}", f"HTTP {status}")
                dated = next((n for n in j["notices"] if n.get("start") or n.get("end")), None)
                if dated:
                    status, h, body = call(f"{cal}?n={dated['n']}&lang=hi")
                    check(status == 200 and body.startswith(b"BEGIN:VCALENDAR") and b"BEGIN:VEVENT" in body,
                          "calendar.ics?n=<dated notice> -> one event", f"HTTP {status}")
                status, h, body = call(cal)
                check(status == 200 and body.startswith(b"BEGIN:VCALENDAR") and body.endswith(b"END:VCALENDAR\r\n"),
                      "calendar.ics (all upcoming) -> 200", f"HTTP {status}")

    failed = [name for ok, name in results if not ok]
    print(f"\n{len(results) - len(failed)}/{len(results)} checks passed")
    for name in failed:
        print(f"  FAILED: {name}")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
