"""End-to-end smoke test against a running stack (docker compose or native):
health of all services, login, a streamed chat that pauses for approval, SoD refusal, approval by finance.

  python scripts/smoke.py [--api http://localhost:8000]
"""

from __future__ import annotations

import argparse
import json
import sys
import time

import httpx

sys.path.insert(
    0, str(__import__("pathlib").Path(__file__).resolve().parents[1] / "packages" / "mandate-common" / "src")
)
from mandate_common.settings import get_settings

DEMO = (
    "Find all pending quotes above $50,000 that have been waiting for approval for more than five days. "
    "Why are they delayed? Prepare follow-ups."
)


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--api", default="http://localhost:8000")
    p.add_argument("--legacy", default="http://localhost:8001")
    p.add_argument("--mcp", default="http://localhost:8002")
    a = p.parse_args()
    for url in (f"{a.legacy}/healthz", f"{a.mcp}/healthz", f"{a.api}/healthz"):
        deadline = time.monotonic() + 180
        while True:
            try:
                if httpx.get(url, timeout=3).status_code == 200:
                    break
            except httpx.HTTPError:
                pass
            if time.monotonic() > deadline:
                print(f"FAIL: {url} not healthy")
                return 1
            time.sleep(2)
    pw = get_settings().demo_password.get_secret_value()
    c = httpx.Client(base_url=a.api, timeout=300)

    def hdr(user: str) -> dict[str, str]:
        r = c.post("/auth/token", data={"username": user, "password": pw})
        r.raise_for_status()
        return {"Authorization": f"Bearer {r.json()['access_token']}"}

    r = c.post("/chat", json={"message": DEMO}, headers=hdr("u_mgr_emea"))
    events = [json.loads(line[5:]) for line in r.text.splitlines() if line.startswith("data:")]
    pause = next((e["data"] for e in reversed(events) if e.get("event") == "approval_required"), None)
    if not pause:
        print("FAIL: run did not pause for approval")
        return 1
    aid = pause["approval_id"]
    own = c.post(f"/approvals/{aid}/decision", json={"decision": "approve"}, headers=hdr("u_mgr_emea"))
    if own.status_code != 403:
        print(f"FAIL: self-approval returned {own.status_code}")
        return 1
    res = c.post(f"/approvals/{aid}/decision", json={"decision": "approve"}, headers=hdr("u_fin_1")).json()
    ok = sum(x["ok"] for x in res["results"])
    print(
        f"approval {aid}: {len(pause['actions'])} actions, self-approval 403, finance -> {res['status']} "
        f"({ok}/{len(res['results'])} executed)"
    )
    verify = c.get("/audit/verify", headers=hdr("u_aud_1")).json()
    print(f"audit chain ok={verify['ok']} rows={verify['checked']}")
    return 0 if res["status"] == "completed" and ok == len(res["results"]) and verify["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
