"""Unit tests for clinical domain rules: eligibility, compatibility, and shelf life."""

from __future__ import annotations

import sys
import unittest
from datetime import date
from pathlib import Path

SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from blood_donor_management.domain import (  # noqa: E402
    assess_donor_eligibility,
    compute_expiry_date,
    get_compatible_donor_groups,
    is_unit_compatible,
    stock_health_level,
)


class DomainRulesTests(unittest.TestCase):
    def test_eligible_donor_passes_all_checks(self) -> None:
        res = assess_donor_eligibility(
            date_of_birth="1995-04-10",
            weight_kg=64.0,
            hemoglobin_g_dl=13.5,
            last_donation_date="2026-01-01",
            as_of=date(2026, 3, 1),  # 59 days later
        )
        self.assertTrue(res.eligible)
        self.assertEqual(res.status, "Eligible")
        self.assertEqual(res.reasons, [])
        self.assertEqual(res.days_remaining, 0)
        self.assertEqual(res.age_years, 30)

    def test_56_day_donation_interval_boundary(self) -> None:
        # Day 55 -> deferred 1 day
        day55 = assess_donor_eligibility(
            date_of_birth="1992-01-01",
            weight_kg=70.0,
            hemoglobin_g_dl=14.0,
            last_donation_date="2026-01-01",
            as_of=date(2026, 2, 25),
        )
        self.assertFalse(day55.eligible)
        self.assertEqual(day55.status, "Deferred")
        self.assertEqual(day55.next_eligible_date, "2026-02-26")
        self.assertEqual(day55.days_remaining, 1)

        # Day 56 -> eligible
        day56 = assess_donor_eligibility(
            date_of_birth="1992-01-01",
            weight_kg=70.0,
            hemoglobin_g_dl=14.0,
            last_donation_date="2026-01-01",
            as_of=date(2026, 2, 26),
        )
        self.assertTrue(day56.eligible)

    def test_age_weight_hemoglobin_and_medical_deferrals(self) -> None:
        leap_young = assess_donor_eligibility(
            date_of_birth="2012-02-29",
            weight_kg=55.0,
            as_of=date(2026, 3, 1),
        )
        self.assertFalse(leap_young.eligible)
        self.assertEqual(leap_young.next_eligible_date, "2030-03-01")

        senior = assess_donor_eligibility(
            date_of_birth="1955-01-01",
            weight_kg=68.0,
            as_of=date(2026, 3, 1),
        )
        self.assertFalse(senior.eligible)
        self.assertIn("exceeds maximum", senior.reasons[0])

        low_wt_hb = assess_donor_eligibility(
            date_of_birth="1995-05-01",
            weight_kg=47.5,
            hemoglobin_g_dl=11.8,
            medical_deferral_until="2026-04-01",
            deferral_reason="Antibiotics",
            as_of=date(2026, 3, 10),
        )
        self.assertFalse(low_wt_hb.eligible)
        self.assertEqual(len(low_wt_hb.reasons), 3)
        self.assertEqual(low_wt_hb.next_eligible_date, "2026-04-01")

        inactive = assess_donor_eligibility(
            date_of_birth="1990-01-01",
            weight_kg=70.0,
            is_active=False,
            as_of=date(2026, 3, 10),
        )
        self.assertFalse(inactive.eligible)
        self.assertEqual(inactive.status, "Inactive")

    def test_component_expiry_dates(self) -> None:
        self.assertEqual(compute_expiry_date("2026-03-01", "Whole Blood"), "2026-04-05")
        self.assertEqual(compute_expiry_date("2026-03-01", "Packed RBC"), "2026-04-12")
        self.assertEqual(compute_expiry_date("2026-03-01", "Platelets"), "2026-03-06")
        self.assertEqual(compute_expiry_date("2026-03-01", "Fresh Frozen Plasma"), "2027-03-01")
        with self.assertRaises(ValueError):
            compute_expiry_date("2026-03-01", "Unknown")

    def test_abo_rh_compatibility_matrix(self) -> None:
        self.assertEqual(get_compatible_donor_groups("O-", "Packed RBC"), ("O-",))
        self.assertEqual(get_compatible_donor_groups("A-", "Whole Blood"), ("A-", "O-"))
        self.assertEqual(
            get_compatible_donor_groups("AB+", "Packed RBC"),
            ("AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"),
        )
        self.assertTrue(is_unit_compatible("O-", "A+", "Packed RBC"))
        self.assertFalse(is_unit_compatible("A+", "O-", "Packed RBC"))

        # Plasma compatibility is reverse of RBCs (AB is universal plasma donor)
        self.assertEqual(get_compatible_donor_groups("AB+", "Fresh Frozen Plasma"), ("AB+", "AB-"))
        self.assertTrue(is_unit_compatible("AB-", "O+", "Fresh Frozen Plasma"))
        self.assertFalse(is_unit_compatible("O-", "AB+", "Fresh Frozen Plasma"))

    def test_stock_health_classification(self) -> None:
        self.assertEqual(stock_health_level(0), "Critical")
        self.assertEqual(stock_health_level(1), "Critical")
        self.assertEqual(stock_health_level(2), "Low")
        self.assertEqual(stock_health_level(3), "Low")
        self.assertEqual(stock_health_level(4), "Healthy")


if __name__ == "__main__":
    unittest.main()
