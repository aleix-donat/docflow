"""Upload the synthetic samples to a running API and print their outcomes.

    python scripts/demo_upload.py --email uploader@demo.local --samples ../samples
    (password read from DEMO_PASSWORD or prompted)
"""

from __future__ import annotations

import argparse
import getpass
import os
import time
from pathlib import Path

import httpx


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://localhost:8000/api/v1")
    p.add_argument("--email", default="uploader@demo.local")
    p.add_argument("--samples", type=Path, default=Path("../samples"))
    p.add_argument("--timeout", type=float, default=120)
    a = p.parse_args()
    pw = os.environ.get("DEMO_PASSWORD") or getpass.getpass("Password: ")
    with httpx.Client(base_url=a.api, timeout=30) as c:
        tok = c.post("/auth/login", json={"email": a.email, "password": pw}).raise_for_status().json()["access_token"]
        c.headers["Authorization"] = f"Bearer {tok}"
        ids = {}
        # Upload the clean invoice first so later copies are detected as duplicates of it.
        files = sorted(a.samples.glob("*.pdf"), key=lambda f: (f.name != "invoice_clean.pdf", f.name))
        for f in files:
            r = c.post("/documents", files={"file": (f.name, f.read_bytes(), "application/pdf")})
            print(f"{f.name:40} -> HTTP {r.status_code}")
            if r.status_code == 202:
                ids[r.json()["id"]] = f.name
            if f.name == "invoice_clean.pdf":
                time.sleep(4)
        deadline = time.time() + a.timeout
        while time.time() < deadline:
            docs = [c.get(f"/documents/{i}").json() for i in ids]
            if all(d["status"] not in ("queued", "processing") for d in docs):
                break
            time.sleep(2)
        for d in docs:
            print(f"{ids[d['id']]:40} {d['status']:13} type={d['document_type']!s:9} "
                  f"errors={sum(v['severity'] == 'error' for v in d['validation_results'])} "
                  f"anomalies={[x['kind'] for x in d['anomalies']]} dups={len(d['duplicates'])}")


if __name__ == "__main__":
    main()
