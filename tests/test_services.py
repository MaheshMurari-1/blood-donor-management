"""Integration tests for BloodBankService workflows and SQLite transactions."""

from __future__ import annotations

import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from blood_donor_management.database import DatabaseManager  # noqa: E402
from blood_donor_management.security import SessionUser  # noqa: E402
from blood_donor_management.seed import seed_database  # noqa: E402
from blood_donor_management.services import (  # noqa: E402
    AuthorizationError,
    BloodBankService,
    ConflictError,
)


class ServiceWorkflowTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.tmp_dir.name) / "test_bank.db"
        self.db = DatabaseManager(self.db_path)
        self.db.initialize()
        self.service = BloodBankService(self.db)

        admin = self.service.create_staff_user(
            username="admin_t", full_name="Admin Test", role="admin", password="Password123!"
        )
        coord = self.service.create_staff_user(
            username="coord_t", full_name="Coord Test", role="coordinator", password="Password123!"
        )
        tech = self.service.create_staff_user(
            username="tech_t", full_name="Tech Test", role="technician", password="Password123!"
        )
        self.admin = SessionUser(admin["id"], admin["username"], admin["full_name"], admin["role"], 9999999999)
        self.coord = SessionUser(coord["id"], coord["username"], coord["full_name"], coord["role"], 9999999999)
        self.tech = SessionUser(tech["id"], tech["username"], tech["full_name"], tech["role"], 9999999999)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_donation_eligibility_and_inventory_creation(self) -> None:
        donor = self.service.register_donor(
            {
                "full_name": "Jordan Rivera",
                "blood_group": "A+",
                "date_of_birth": "1993-08-20",
                "gender": "Female",
                "phone": "+1-555-0201",
                "city": "Metro",
                "weight_kg": 61.5,
                "hemoglobin_g_dl": 13.4,
            },
            self.coord,
        )
        self.assertTrue(donor["eligibility"]["eligible"])

        donation_date = (date.today() - timedelta(days=5)).isoformat()
        res = self.service.record_donation(
            {
                "donor_id": donor["id"],
                "component": "Packed RBC",
                "donation_date": donation_date,
                "volume_ml": 300,
                "hemoglobin_g_dl": 13.2,
            },
            self.coord,
        )
        self.assertEqual(res["unit"]["screening_status"], "Pending")
        self.assertEqual(res["unit"]["status"], "Available")

        # Donor is now deferred for 56 days -> second donation today must fail!
        with self.assertRaises(ConflictError):
            self.service.record_donation(
                {
                    "donor_id": donor["id"],
                    "component": "Whole Blood",
                    "donation_date": date.today().isoformat(),
                    "volume_ml": 450,
                    "hemoglobin_g_dl": 13.5,
                },
                self.coord,
            )

        updated_donor = self.service.get_donor_detail(donor["id"])
        self.assertEqual(updated_donor["total_donations"], 1)
        self.assertFalse(updated_donor["eligibility"]["eligible"])

    def test_screening_rbac_and_reactive_quarantine(self) -> None:
        donor = self.service.register_donor(
            {
                "full_name": "Samir Patel",
                "blood_group": "O-",
                "date_of_birth": "1990-01-10",
                "gender": "Male",
                "phone": "+1-555-0202",
                "city": "Metro",
                "weight_kg": 72.0,
            },
            self.coord,
        )
        unit = self.service.record_donation(
            {
                "donor_id": donor["id"],
                "component": "Whole Blood",
                "donation_date": date.today().isoformat(),
                "volume_ml": 450,
                "hemoglobin_g_dl": 14.2,
            },
            self.coord,
        )["unit"]

        # Coordinator cannot clear lab screening
        with self.assertRaises(AuthorizationError):
            self.service.update_blood_unit(unit["id"], {"screening_status": "Cleared"}, self.coord)

        # Technician marks reactive -> auto-discarded and permanently quarantined
        quarantined = self.service.update_blood_unit(
            unit["id"], {"screening_status": "Reactive"}, self.tech
        )
        self.assertEqual(quarantined["screening_status"], "Reactive")
        self.assertEqual(quarantined["status"], "Discarded")

        with self.assertRaises(ConflictError):
            self.service.update_blood_unit(unit["id"], {"screening_status": "Cleared"}, self.admin)

    def test_exact_match_plus_fefo_and_atomic_fulfillment(self) -> None:
        today = date.today()
        # Create O- donor (collected 20 days ago -> expires sooner) and A+ donor (collected 5 days ago)
        d_oneg = self.service.register_donor(
            {
                "full_name": "Univ Donor",
                "blood_group": "O-",
                "date_of_birth": "1991-03-11",
                "gender": "Male",
                "phone": "+1-555-0301",
                "city": "Metro",
                "weight_kg": 75.0,
            },
            self.coord,
        )
        d_apos_older = self.service.register_donor(
            {
                "full_name": "A+ Older Donor",
                "blood_group": "A+",
                "date_of_birth": "1991-04-11",
                "gender": "Female",
                "phone": "+1-555-0302",
                "city": "Metro",
                "weight_kg": 60.0,
            },
            self.coord,
        )
        d_apos_newer = self.service.register_donor(
            {
                "full_name": "A+ Newer Donor",
                "blood_group": "A+",
                "date_of_birth": "1991-05-11",
                "gender": "Male",
                "phone": "+1-555-0303",
                "city": "Metro",
                "weight_kg": 78.0,
            },
            self.coord,
        )

        u_oneg = self.service.record_donation(
            {
                "donor_id": d_oneg["id"],
                "component": "Packed RBC",
                "donation_date": (today - timedelta(days=25)).isoformat(),
                "hemoglobin_g_dl": 14.5,
                "screening_status": "Cleared",
            },
            self.tech,
        )["unit"]
        u_apos_older = self.service.record_donation(
            {
                "donor_id": d_apos_older["id"],
                "component": "Packed RBC",
                "donation_date": (today - timedelta(days=15)).isoformat(),
                "hemoglobin_g_dl": 13.5,
                "screening_status": "Cleared",
            },
            self.tech,
        )["unit"]
        u_apos_newer = self.service.record_donation(
            {
                "donor_id": d_apos_newer["id"],
                "component": "Packed RBC",
                "donation_date": (today - timedelta(days=2)).isoformat(),
                "hemoglobin_g_dl": 14.0,
                "screening_status": "Cleared",
            },
            self.tech,
        )["unit"]

        req = self.service.create_blood_request(
            {
                "patient_name": "Patient Alpha",
                "hospital_name": "City General",
                "blood_group": "A+",
                "component": "Packed RBC",
                "units_requested": 2,
                "urgency": "Urgent",
                "required_by_date": today.isoformat(),
            },
            self.coord,
        )

        match_res = self.service.find_compatible_units(req["id"])
        ordered_ids = [u["id"] for u in match_res["units"]]
        # Exact match A+ (older expiry first, then newer expiry) before compatible O-
        self.assertEqual(ordered_ids, [u_apos_older["id"], u_apos_newer["id"], u_oneg["id"]])

        # Partial fulfillment of 1 unit via auto_count
        partial = self.service.fulfill_blood_request(req["id"], {"auto_count": 1}, self.coord)
        self.assertEqual(partial["request"]["status"], "Partially Fulfilled")
        self.assertEqual(partial["issued_units"][0]["id"], u_apos_older["id"])

        # Attempting to re-issue the already issued unit fails
        with self.assertRaises(ConflictError):
            self.service.fulfill_blood_request(
                req["id"], {"unit_ids": [u_apos_older["id"]]}, self.coord
            )

        # Fulfill remaining 1 unit
        done = self.service.fulfill_blood_request(
            req["id"], {"unit_ids": [u_apos_newer["id"]]}, self.coord
        )
        self.assertEqual(done["request"]["status"], "Fulfilled")
        self.assertEqual(done["request"]["units_fulfilled"], 2)

    def test_expiry_scan_and_seed_idempotency(self) -> None:
        seed_path = Path(self.tmp_dir.name) / "seeded.db"
        seed_db = DatabaseManager(seed_path)
        first = seed_database(seed_db)
        second = seed_database(seed_db)
        self.assertTrue(first["seeded"])
        self.assertFalse(second["seeded"])

        svc = BloodBankService(seed_db)
        # Future expiry scan 400 days ahead expires all non-issued/non-discarded units
        scan = svc.run_expiry_scan(self.admin, as_of=date.today() + timedelta(days=400))
        self.assertGreater(scan["expired_count"], 0)


if __name__ == "__main__":
    unittest.main()
