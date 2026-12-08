"""End-to-end HTTP REST API integration tests using an ephemeral server."""

from __future__ import annotations

import json
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
from datetime import date
from http.cookiejar import CookieJar
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from blood_donor_management.config import AppConfig  # noqa: E402
from blood_donor_management.database import DatabaseManager  # noqa: E402
from blood_donor_management.seed import seed_database  # noqa: E402
from blood_donor_management.server import create_server  # noqa: E402


class ApiClient:
    """Minimal cookie-aware HTTP JSON client for API testing."""

    def __init__(self, base_url: str) -> None:
        self.base_url = base_url
        self.cookies = CookieJar()
        self.opener = urllib.request.build_opener(
            urllib.request.HTTPCookieProcessor(self.cookies)
        )

    def request(
        self, method: str, path: str, body: dict | None = None
    ) -> tuple[int, dict | str, dict]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Content-Type": "application/json"} if body is not None else {}
        req = urllib.request.Request(
            f"{self.base_url}{path}", data=data, headers=headers, method=method
        )
        try:
            with self.opener.open(req, timeout=5) as resp:
                raw = resp.read().decode("utf-8")
                ct = resp.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ct else raw
                return resp.status, parsed, dict(resp.headers)
        except urllib.error.HTTPError as err:
            try:
                raw = err.read().decode("utf-8")
                ct = err.headers.get("Content-Type", "")
                parsed = json.loads(raw) if "application/json" in ct else raw
                return err.code, parsed, dict(err.headers)
            finally:
                err.close()


class BloodBankApiTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "api_test.db"
        db = DatabaseManager(self.db_path)
        seed_database(db)

        config = AppConfig(db_path=self.db_path, host="127.0.0.1", port=0)
        self.server = create_server(config)
        port = self.server.server_address[1]
        self.base_url = f"http://127.0.0.1:{port}"
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    def tearDown(self) -> None:
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=3)
        self.tmp_dir.cleanup()

    def test_static_assets_and_auth_protection(self) -> None:
        client = ApiClient(self.base_url)

        status, html, _ = client.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn("HemaCare", html)

        status, css, css_hdrs = client.request("GET", "/styles.css")
        self.assertEqual(status, 200)
        self.assertIn("text/css", css_hdrs.get("Content-Type", ""))
        self.assertIn("--primary", css)

        status, js, js_hdrs = client.request("GET", "/app.js")
        self.assertEqual(status, 200)
        self.assertIn("javascript", js_hdrs.get("Content-Type", ""))
        self.assertIn("loadDashboard", js)

        status, _, _ = client.request("GET", "/api/health")
        self.assertEqual(status, 200)

        # Unauthenticated request must return 401
        status, payload, _ = client.request("GET", "/api/donors")
        self.assertEqual(status, 401)
        self.assertIn("error", payload)

        # Bad login rejected
        status, _, _ = client.request(
            "POST", "/api/auth/login", {"username": "admin", "password": "wrong"}
        )
        self.assertEqual(status, 401)

        # Static path traversal rejected
        status, _, _ = client.request("GET", "/../../pyproject.toml")
        self.assertIn(status, (403, 404))

    def test_end_to_end_clinical_lifecycle_via_http(self) -> None:
        coord = ApiClient(self.base_url)
        tech = ApiClient(self.base_url)

        # Sign in as coordinator and technician in separate sessions
        st, me, _ = coord.request(
            "POST", "/api/auth/login", {"username": "coordinator", "password": "Coord@2026"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(me["user"]["role"], "coordinator")

        st, me_tech, _ = tech.request(
            "POST", "/api/auth/login", {"username": "tech", "password": "Tech@2026"}
        )
        self.assertEqual(st, 200)
        self.assertEqual(me_tech["user"]["role"], "technician")

        # 1. Coordinator registers a new AB- donor
        st, created_donor, _ = coord.request(
            "POST",
            "/api/donors",
            {
                "full_name": "Elena Rostova",
                "blood_group": "AB-",
                "date_of_birth": "1994-09-12",
                "gender": "Female",
                "phone": "+1-555-9901",
                "city": "Oakdale",
                "weight_kg": 59.0,
                "hemoglobin_g_dl": 13.8,
            },
        )
        self.assertEqual(st, 201)
        donor_id = created_donor["donor"]["id"]

        # 2. Coordinator records a Platelets donation (status Pending screening)
        st, don_res, _ = coord.request(
            "POST",
            "/api/donations",
            {
                "donor_id": donor_id,
                "component": "Platelets",
                "donation_date": date.today().isoformat(),
                "volume_ml": 250,
                "hemoglobin_g_dl": 13.7,
            },
        )
        self.assertEqual(st, 201)
        unit_id = don_res["unit"]["id"]

        # 3. Coordinator cannot clear screening (403); Lab technician clears it (200)
        st, _, _ = coord.request("PATCH", f"/api/units/{unit_id}", {"screening_status": "Cleared"})
        self.assertEqual(st, 403)

        st, cleared, _ = tech.request("PATCH", f"/api/units/{unit_id}", {"screening_status": "Cleared"})
        self.assertEqual(st, 200)
        self.assertEqual(cleared["unit"]["screening_status"], "Cleared")

        # 4. Technician cannot create hospital requests (403); Coordinator creates request (201)
        req_payload = {
            "patient_name": "Case #9001",
            "hospital_name": "Oakdale General",
            "blood_group": "AB-",
            "component": "Platelets",
            "units_requested": 1,
            "urgency": "Emergency",
            "required_by_date": date.today().isoformat(),
        }
        st, _, _ = tech.request("POST", "/api/requests", req_payload)
        self.assertEqual(st, 403)

        st, req_res, _ = coord.request("POST", "/api/requests", req_payload)
        self.assertEqual(st, 201)
        req_id = req_res["request"]["id"]

        # 5. Match compatible units and issue the newly cleared AB- unit
        st, match_res, _ = coord.request("GET", f"/api/requests/{req_id}/compatible-units")
        self.assertEqual(st, 200)
        matched_ids = [u["id"] for u in match_res["units"]]
        self.assertIn(unit_id, matched_ids)

        st, fulfill_res, _ = coord.request(
            "POST", f"/api/requests/{req_id}/fulfill", {"unit_ids": [unit_id]}
        )
        self.assertEqual(st, 200)
        self.assertEqual(fulfill_res["request"]["status"], "Fulfilled")

        # 6. Verify dashboard, audit log, and CSV export
        st, dash, _ = coord.request("GET", "/api/dashboard")
        self.assertEqual(st, 200)
        self.assertGreaterEqual(dash["kpis"]["total_donors"], 13)

        st, csv_body, csv_headers = coord.request("GET", "/api/exports/units.csv")
        self.assertEqual(st, 200)
        self.assertIn("text/csv", csv_headers.get("Content-Type", ""))
        self.assertIn(don_res["unit"]["unit_code"], csv_body)


if __name__ == "__main__":
    unittest.main()
