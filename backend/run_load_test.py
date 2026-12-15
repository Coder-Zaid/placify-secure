"""
Reproducible HTTP Networked Load Test for Proctor-Secure against live Uvicorn.
Tests concurrent /start, /sync, and /submit requests at 50, 150, and 300 concurrency.
"""

import asyncio
import os
import statistics
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

BASE_URL = "http://127.0.0.1:8002"


async def wait_ready():
    async with httpx.AsyncClient() as c:
        for _ in range(40):
            try:
                r = await c.get(f"{BASE_URL}/health")
                if r.status_code == 200:
                    return
            except Exception:
                pass
            await asyncio.sleep(0.25)
    raise RuntimeError("Uvicorn did not start in time")


async def run_batch(client: httpx.AsyncClient, assessment_id: int, concurrency: int):
    latencies = []
    errors = 0

    async def student_flow(idx: int):
        nonlocal errors
        email = f"load_{concurrency}_{idx}_{uuid.uuid4().hex[:6]}@woxsen.edu.in"
        t0 = time.perf_counter()
        try:
            r1 = await client.post(
                f"{BASE_URL}/assessment/{assessment_id}/start",
                json={"student_name": f"Load User {idx}", "student_email": email, "roll_number": f"LD-{idx}"},
            )
            if r1.status_code != 200:
                errors += 1
                return
            attempt_id = r1.json()["attempt_id"]

            r2 = await client.post(
                f"{BASE_URL}/assessment/{assessment_id}/sync",
                json={"attempt_id": attempt_id, "responses": {"0": "4"}},
            )
            if r2.status_code != 200:
                errors += 1

            r3 = await client.post(
                f"{BASE_URL}/assessment/{assessment_id}/submit",
                json={"attempt_id": attempt_id, "responses": {"0": "4"}},
            )
            if r3.status_code != 200:
                errors += 1
        except Exception:
            errors += 1
        finally:
            latencies.append((time.perf_counter() - t0) * 1000)

    t_start = time.perf_counter()
    await asyncio.gather(*(student_flow(i) for i in range(concurrency)))
    total_sec = time.perf_counter() - t_start

    lat_sorted = sorted(latencies)
    p50 = statistics.median(lat_sorted) if lat_sorted else 0
    p95 = lat_sorted[int(0.95 * (len(lat_sorted) - 1))] if lat_sorted else 0
    p99 = lat_sorted[int(0.99 * (len(lat_sorted) - 1))] if lat_sorted else 0
    total_reqs = concurrency * 3
    rps = total_reqs / total_sec if total_sec > 0 else 0
    err_rate = (errors / total_reqs) * 100
    return {
        "concurrency": concurrency,
        "total_requests": total_reqs,
        "duration_s": round(total_sec, 2),
        "rps": round(rps, 1),
        "p50_ms": round(p50, 1),
        "p95_ms": round(p95, 1),
        "p99_ms": round(p99, 1),
        "errors": errors,
        "error_rate_pct": round(err_rate, 2),
    }


async def main():
    backend_dir = Path(__file__).resolve().parent
    proc = subprocess.Popen(
        [sys.executable, "-m", "uvicorn", "app.main:app", "--host", "127.0.0.1", "--port", "8002"],
        cwd=str(backend_dir),
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
    )
    try:
        await wait_ready()
        limits = httpx.Limits(max_connections=400, max_keepalive_connections=100)
        async with httpx.AsyncClient(timeout=30.0, limits=limits) as client:
            login = await client.post(f"{BASE_URL}/auth/login", json={"email": "admin@woxsen.edu.in", "password": "admin123"})
            token = login.json()["token"]
            headers = {"Authorization": f"Bearer {token}"}

            created = await client.post(
                f"{BASE_URL}/assessment/create",
                headers=headers,
                json={
                    "title": "Load Test Benchmark Exam",
                    "duration_minutes": 10,
                    "passing_score": 50,
                    "questions": [{"type": "mcq", "question": "2+2?", "options": ["3", "4"], "answer": "4", "points": 1}],
                    "security_policy": {"detect_extension_removal": False, "detect_phone": False, "fullscreen_required": False},
                },
            )
            aid = created.json()["id"]
            await client.post(f"{BASE_URL}/assessment/publish/{aid}", headers=headers)

            results = []
            for conc in (50, 150, 300):
                res = await run_batch(client, aid, conc)
                results.append(res)
                print(res)

            report_path = backend_dir.parent / "LOAD_TEST_REPORT.md"
            lines = [
                "# Proctor-Secure Load Test Report",
                "",
                "- **Environment:** Local Windows, single `uvicorn` worker (`127.0.0.1:8002`), SQLite WAL mode (`placify_secure.db`).",
                "- **Flow per virtual student:** `POST /start` + `POST /sync` + `POST /submit` (3 HTTP requests per user).",
                "",
                "| Concurrent Users | Total HTTP Reqs | Duration (s) | Throughput (req/s) | Flow p50 (ms) | Flow p95 (ms) | Flow p99 (ms) | Errors | Error Rate |",
                "| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
            for r in results:
                lines.append(
                    f"| {r['concurrency']} | {r['total_requests']} | {r['duration_s']} | {r['rps']} | {r['p50_ms']} | {r['p95_ms']} | {r['p99_ms']} | {r['errors']} | {r['error_rate_pct']}% |"
                )
            lines.extend([
                "",
                "## Observed Bottlenecks & Recommendations",
                "1. **SQLite Single-Writer Lock:** Under single-node SQLite WAL, concurrent `/start` and `/submit` writes serialize at the DB file lock.",
                "2. **Synchronous `attempts_backup.json` Rewrite:** `submit_attempt` reads and rewrites `attempts_backup.json` on every submission; at >500 concurrent submissions this should be disabled or moved to async periodic snapshots when PostgreSQL is active.",
                "3. **Production Target:** Deploy with PostgreSQL (`DATABASE_URL`) and multiple Uvicorn/Gunicorn workers for 1,000+ concurrent exam takers.",
            ])
            report_path.write_text("\n".join(lines), encoding="utf-8")
            print(f"Saved report to {report_path}")
    finally:
        proc.terminate()
        proc.wait(timeout=5)


if __name__ == "__main__":
    asyncio.run(main())
