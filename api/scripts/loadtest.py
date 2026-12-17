"""Load test: many users starting turns at once, measuring queueing and turnaround.

    cd api && .venv/bin/python scripts/loadtest.py --base-url http://localhost:8080 --users 100 --turns 1

Signs in with the dev login, so it runs against a local or Compose stack (ENV=local). Point the stack at the test
runner image (RUNNER_IMAGE=unitool-runner:test) to measure the platform itself (API, queue, workers, launcher, a
container per turn) without paying for Claude; use the real runner image on staging to measure end to end.

Reports, for each turn: start delay (sent -> started by a worker) and turnaround (sent -> reply), as p50, p95 and
max, plus failures and rate-limit refusals. Each simulated user has their own account, because the platform caps
running turns per user.
"""
from __future__ import annotations

import argparse
import asyncio
import statistics
import sys
import time
from datetime import datetime

import httpx


def pct(values: list[float], p: float) -> float:
    if not values:
        return 0.0
    values = sorted(values)
    return values[min(len(values) - 1, int(round(p / 100 * (len(values) - 1))))]


async def one_user(n: int, args: argparse.Namespace, results: list[dict]) -> None:
    async with httpx.AsyncClient(base_url=args.base_url, timeout=30) as c:
        r = await c.post("/auth/dev-login", json={"email": f"load{n:04d}@{args.domain}", "name": f"Load {n}"})
        if r.status_code != 200:
            results.append({"ok": False, "why": f"login {r.status_code}"})
            return
        headers = {"X-CSRF-Token": c.cookies.get("us_csrf", "")}
        cid = None
        for t in range(args.turns):
            sent = time.time()
            body = {"skillId": args.tool, "text": f"{args.prompt} (user {n}, turn {t})"}
            r = await (c.post("/api/conversations", json=body, headers=headers) if cid is None else
                       c.post(f"/api/conversations/{cid}/messages", json={"text": body["text"]}, headers=headers))
            if r.status_code != 200:
                results.append({"ok": False, "why": f"send {r.status_code}"})
                return
            cid = r.json()["id"]
            run_id = r.json()["runId"]
            deadline = sent + args.timeout
            while time.time() < deadline:
                await asyncio.sleep(0.5)
                d = (await c.get(f"/api/conversations/{cid}")).json()
                run = next((x for x in d["runs"] if x["id"] == run_id), None)
                if run and run["status"] in ("done", "failed") and not d["busy"]:
                    started = datetime.fromisoformat(run["startedAt"]).timestamp() if run["startedAt"] else sent
                    results.append({"ok": run["status"] == "done", "why": run["error"][:80],
                                    "start_delay": started - sent, "turnaround": time.time() - sent})
                    break
            else:
                results.append({"ok": False, "why": "timed out"})
                return


async def main_async(args: argparse.Namespace) -> int:
    results: list[dict] = []
    began = time.time()
    await asyncio.gather(*(one_user(n, args, results) for n in range(args.users)))
    took = time.time() - began
    ok = [r for r in results if r["ok"]]
    failed = [r for r in results if not r["ok"]]
    delays = [r["start_delay"] for r in ok]
    turns = [r["turnaround"] for r in ok]
    print(f"{args.users} users x {args.turns} turn(s) on {args.tool} in {took:.1f} s")
    print(f"  finished {len(ok)}, failed {len(failed)}")
    print(f"  start delay   p50 {pct(delays, 50):6.1f} s   p95 {pct(delays, 95):6.1f} s   max {max(delays, default=0):6.1f} s")
    print(f"  turnaround    p50 {pct(turns, 50):6.1f} s   p95 {pct(turns, 95):6.1f} s   max {max(turns, default=0):6.1f} s")
    if turns:
        print(f"  throughput    {len(ok) / took:.2f} turns/s, mean turnaround {statistics.mean(turns):.1f} s")
    reasons: dict[str, int] = {}
    for r in failed:
        reasons[r["why"]] = reasons.get(r["why"], 0) + 1
    for why, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"  failure x{count}: {why}")
    return 0 if not failed else 1


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--base-url", default="http://localhost:8080")
    ap.add_argument("--users", type=int, default=20)
    ap.add_argument("--turns", type=int, default=1)
    ap.add_argument("--tool", default="qna")
    ap.add_argument("--prompt", default="In one line: what is a picklist?")
    ap.add_argument("--domain", default="unicommerce.com")
    ap.add_argument("--timeout", type=float, default=600)
    return asyncio.run(main_async(ap.parse_args()))


if __name__ == "__main__":
    sys.exit(main())
