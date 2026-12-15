# Proctor-Secure Load Test Report

- **Environment:** Local Windows, single `uvicorn` worker (`127.0.0.1:8002`), SQLite WAL mode (`placify_secure.db`).
- **Flow per virtual student:** `POST /start` + `POST /sync` + `POST /submit` (3 HTTP requests per user).

| Concurrent Users | Total HTTP Reqs | Duration (s) | Throughput (req/s) | Flow p50 (ms) | Flow p95 (ms) | Flow p99 (ms) | Errors | Error Rate |
| ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 50 | 150 | 4.35 | 34.4 | 3525.5 | 4334.4 | 4338.2 | 0 | 0.0% |
| 150 | 450 | 9.87 | 45.6 | 7412.5 | 9433.1 | 9726.4 | 0 | 0.0% |
| 300 | 900 | 39.56 | 22.8 | 13115.4 | 36451.2 | 39131.5 | 26 | 2.89% |

## Observed Bottlenecks & Recommendations
1. **SQLite Single-Writer Lock:** Under single-node SQLite WAL, concurrent `/start` and `/submit` writes serialize at the DB file lock.
2. **Synchronous `attempts_backup.json` Rewrite:** `submit_attempt` reads and rewrites `attempts_backup.json` on every submission; at >500 concurrent submissions this should be disabled or moved to async periodic snapshots when PostgreSQL is active.
3. **Production Target:** Deploy with PostgreSQL (`DATABASE_URL`) and multiple Uvicorn/Gunicorn workers for 1,000+ concurrent exam takers.