"""
End-to-End Backend API Test:
1. Enforces Bearer JWT auth (401 unauthenticated, 403 non-admin on admin routes)
2. Tests instructor register -> admin approve -> login -> create & publish assessment
3. Verifies no-extension & phone-detection policy toggles
4. Simulates student start -> per-question sync -> submit
5. Verifies student data & score persist in analytics and monitor endpoints
"""

import asyncio
import sys
import uuid
from pathlib import Path

import httpx

sys.path.insert(0, str(Path(__file__).resolve().parent / "app"))
from main import app  # noqa: E402


async def run_e2e():
    transport = httpx.ASGITransport(app=app)
    async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
        # 1. Unauthenticated requests must be rejected with 401
        for path in ["/assessment/list", "/auth/instructors", "/auth/me", "/auth/oauth/session"]:
            r = await client.get(path)
            assert r.status_code == 401, f"Expected 401 on {path}, got {r.status_code}"
        print("[PASS] Unauthenticated protected routes return 401")

        # 1b. OAuth providers endpoint & unconfigured guard
        prov_res = await client.get("/auth/oauth/providers")
        assert prov_res.status_code == 200
        assert "google" in prov_res.json() and "microsoft" in prov_res.json()
        print("[PASS] OAuth providers status endpoint responds cleanly")

        # 2. Admin login -> receives JWT token
        login_res = await client.post("/auth/login", json={"email": "admin@woxsen.edu.in", "password": "admin123"})
        assert login_res.status_code == 200, login_res.text
        admin_token = login_res.json()["token"]
        admin_headers = {"Authorization": f"Bearer {admin_token}"}
        print("[PASS] Admin login issued signed JWT token")

        # 3. Register new faculty -> pending approval -> admin approves -> faculty logs in
        faculty_email = f"faculty_{uuid.uuid4().hex[:6]}@woxsen.edu.in"
        reg_res = await client.post(
            "/auth/register",
            json={"name": "Dr. E2E Faculty", "email": faculty_email, "password": "Password123"},
        )
        assert reg_res.status_code == 200, reg_res.text
        faculty_id = reg_res.json()["instructor"]["id"]

        pending_login = await client.post("/auth/login", json={"email": faculty_email, "password": "Password123"})
        assert pending_login.status_code == 403, "Unapproved faculty should receive 403"

        approve_res = await client.post(f"/auth/instructors/{faculty_id}/approve", headers=admin_headers)
        assert approve_res.status_code == 200, approve_res.text

        fac_login = await client.post("/auth/login", json={"email": faculty_email, "password": "Password123"})
        assert fac_login.status_code == 200, fac_login.text
        fac_token = fac_login.json()["token"]
        fac_headers = {"Authorization": f"Bearer {fac_token}"}

        # Non-admin faculty must get 403 on admin-only routes
        r_admin = await client.get("/auth/instructors", headers=fac_headers)
        assert r_admin.status_code == 403, f"Expected 403 for non-admin, got {r_admin.status_code}"
        print("[PASS] Faculty registration, admin approval, and RBAC 403 enforced")

        # 4. Create & publish assessment with detect_extension_removal=False, detect_phone=False
        create_res = await client.post(
            "/assessment/create",
            headers=fac_headers,
            json={
                "title": "E2E Auth & No-Extension Exam",
                "duration_minutes": 15,
                "passing_score": 50,
                "questions": [
                    {"type": "mcq", "question": "2 + 2 = ?", "options": ["3", "4", "5"], "answer": "4", "points": 1},
                    {"type": "mcq", "question": "Capital of India?", "options": ["Mumbai", "New Delhi"], "answer": "New Delhi", "points": 1},
                    {"type": "true_false", "question": "The Earth is round.", "options": ["True", "False"], "answer": "True", "points": 1},
                ],
                "security_policy": {
                    "detect_extension_removal": False,
                    "detect_phone": False,
                    "fullscreen_required": False,
                    "max_warnings": 4,
                    "grace_period_seconds": 3,
                },
            },
        )
        assert create_res.status_code == 200, create_res.text
        assessment_id = create_res.json()["id"]

        pub_res = await client.post(f"/assessment/publish/{assessment_id}", headers=fac_headers)
        assert pub_res.status_code == 200, pub_res.text
        access_code = pub_res.json()["access_code"]
        print(f"[PASS] Assessment {assessment_id} created & published (code={access_code})")

        # 5. Student joins & completes exam
        join_res = await client.get(f"/assessment/join/{access_code}")
        assert join_res.status_code == 200, join_res.text
        assert join_res.json()["security_policy"]["detect_extension_removal"] is False
        assert join_res.json()["security_policy"]["detect_phone"] is False

        student_email = f"student_{uuid.uuid4().hex[:6]}@woxsen.edu.in"
        start_res = await client.post(
            f"/assessment/{assessment_id}/start",
            json={"student_name": "E2E Student", "student_email": student_email, "roll_number": "E2E-001"},
        )
        assert start_res.status_code == 200, start_res.text
        attempt_id = start_res.json()["attempt_id"]

        # Sync answers one question at a time (matching 1-question-per-page Proceed flow)
        for idx, ans in [("0", "4"), ("1", "New Delhi"), ("2", "True")]:
            sync_res = await client.post(
                f"/assessment/{assessment_id}/sync",
                json={"attempt_id": attempt_id, "responses": {idx: ans}},
            )
            assert sync_res.status_code == 200, sync_res.text

        submit_res = await client.post(
            f"/assessment/{assessment_id}/submit",
            json={"attempt_id": attempt_id, "responses": {"0": "4", "1": "New Delhi", "2": "True"}},
        )
        assert submit_res.status_code == 200, submit_res.text
        assert submit_res.json()["score"] == 100.0
        print("[PASS] Student started, synced per-question, and submitted with 100.0% score")

        # 6. Verify persistence in Admin Portal analytics & monitor
        analytics_res = await client.get(f"/assessment/{assessment_id}/analytics", headers=fac_headers)
        assert analytics_res.status_code == 200, analytics_res.text
        assert analytics_res.json()["completed"] == 1

        monitor_res = await client.get(f"/assessment/{assessment_id}/monitor", headers=fac_headers)
        assert monitor_res.status_code == 200, monitor_res.text
        students = monitor_res.json()["students"]
        assert any(s["attempt_id"] == attempt_id and s["score"] == 100.0 for s in students), "Student missing from monitor!"
        print("[PASS] Student attempt & score persisted in Admin Portal analytics & monitor")


if __name__ == "__main__":
    asyncio.run(run_e2e())
