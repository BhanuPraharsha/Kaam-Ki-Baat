"""End-to-end test of the deployed backend, the same flow the web page uses:
POST /uploads -> POST the file to S3 (presigned) -> poll GET /jobs/{id} until DONE/FAILED,
then check the voice notes (P3) and the calendar file (P2).

Usage (from any folder): python scripts/e2e_upload.py <API_URL> [chat.txt]
Saves digest_hi.mp3, digest_en.mp3 and kaam-ki-baat.ics into ./e2e-out/ to listen to / import.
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
    default = Path(__file__).resolve().parent.parent / "data/samples/society_dec.txt"
    path = Path(sys.argv[2]) if len(sys.argv) > 2 else default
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

    out = Path("e2e-out")
    out.mkdir(exist_ok=True)
    audio = j.get("audio") or {}
    print("\nP3 voice:", "OK" if set(audio) == {"hi", "en"} else f"MISSING ({sorted(audio)}) - check ProcessExportFunction logs")
    for lang, url in audio.items():
        with urllib.request.urlopen(url, timeout=30) as r:
            data = r.read()
        (out / f"digest_{lang}.mp3").write_bytes(data)
        print(f"  {lang}: {len(data) // 1024} KB -> {out / f'digest_{lang}.mp3'}")

    with urllib.request.urlopen(f"{api}/jobs/{job}/calendar.ics?lang=hi", timeout=30) as r:
        ics = r.read().decode()
    (out / "kaam-ki-baat.ics").write_text(ics, newline="")
    print(f"P2 calendar: {ics.count('BEGIN:VEVENT')} events -> {out / 'kaam-ki-baat.ics'}")


if __name__ == "__main__":
    main()
