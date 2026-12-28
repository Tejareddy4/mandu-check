"""Minimal client for the Mandu Check API (standard library only).

    python clients/python_client.py page.jpg --url http://localhost:8000 --key YOUR_KEY
"""
import argparse
import json
import mimetypes
import urllib.request
import uuid
from pathlib import Path


def check(path: str, url: str, key: str = "", profile: str = "prescription") -> dict:
    boundary = uuid.uuid4().hex
    data = Path(path).read_bytes()
    ctype = mimetypes.guess_type(path)[0] or "image/jpeg"
    body = (f"--{boundary}\r\nContent-Disposition: form-data; name=\"file\"; filename=\"{Path(path).name}\"\r\n"
            f"Content-Type: {ctype}\r\n\r\n").encode() + data + f"\r\n--{boundary}--\r\n".encode()
    headers = {"Content-Type": f"multipart/form-data; boundary={boundary}"}
    if key:
        headers["X-API-Key"] = key
    req = urllib.request.Request(f"{url.rstrip('/')}/v1/check?profile={profile}", data=body, headers=headers)
    with urllib.request.urlopen(req, timeout=300) as r:
        return json.loads(r.read().decode())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--url", default="http://localhost:8000")
    ap.add_argument("--key", default="")
    a = ap.parse_args()
    res = check(a.image, a.url, a.key)
    for line in res["lines"]:
        m = line["medicine"]
        print(f"{line['decision'].upper():<7} {m['name']} {m['strength']} {m['unit']} {m['frequency']} "
              f"{m['duration_days']}d {'; '.join(line['reasons'])}")
