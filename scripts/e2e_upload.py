"""End-to-end test of the deployed backend, the same flow the web page uses:
POST /uploads -> POST the file to S3 (presigned) -> poll GET /jobs/{id} until DONE/FAILED.

Usage: python scripts/e2e_upload.py <API_URL> [chat.txt]
"""

import json
import sys
import time
import urllib.request
import uuid
from pathlib import Path


def call(url, data=None, headers=None, method=None):
    req = urllib.request.Request(url, data=data, headers=headers or {}, method=method)
    with urllib.request.urlopen(req, timeout=30) as r:
        body = r.read()
        return r.status, json.loads(body) if body else None


def multipart(fields: dict, filename: str, content: bytes) -> tuple[bytes, str]:
    b = uuid.uuid4().hex
    parts = [f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in fields.items()]
    parts.append(f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="{filename}"\r\n\r\n'.encode() + content + b"\r\n")
    return b"".join(parts) + f"--{b}--\r\n".encode(), f"multipart/form-data; boundary={b}"


def main():
    api = sys.argv[1].rstrip("/")
    path = Path(sys.argv[2] if len(sys.argv) > 2 else "data/samples/society_dec.txt")
    _, up = call(f"{api}/uploads", json.dumps({"filename": path.name}).encode(), {"content-type": "application/json"})
    job = up["jobId"]
    print("job", job)
    body, ctype = multipart(up["upload"]["fields"], path.name, path.read_bytes())
    status, _ = call(up["upload"]["url"], body, {"content-type": ctype}, "POST")
    print("S3 upload: HTTP", status, "(204 = ok)")

    t0 = time.monotonic()
    while True:
        _, j = call(f"{api}/jobs/{job}")
        print(f"{time.monotonic() - t0:5.0f}s {j['status']} {j.get('progress', '')}")
        if j["status"] in ("DONE", "FAILED"):
            break
        time.sleep(3)
    if j["status"] == "FAILED":
        sys.exit(f"FAILED: {j.get('error')}")
    print(json.dumps(j["stats"], indent=2))
    print(j["digest_en"], "\n")
    print(j["digest_hi"], "\n")
    print(len(j["notices"]), "notices")


if __name__ == "__main__":
    main()
