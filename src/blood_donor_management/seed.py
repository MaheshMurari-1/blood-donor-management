"""Idempotent demo dataset generator for HemaCare Blood Donor Management."""

from __future__ import annotations

from datetime import date, timedelta
from typing import Any

from . import repositories as repo
from .database import DatabaseManager
from .domain import compute_expiry_date
from .security import hash_password

DEMO_USERS: list[tuple[str, str, str, str]] = [
    ("admin", "Dr. Elena Vance", "admin", "Admin@2026"),
    ("coordinator", "Marcus Reid", "coordinator", "Coord@2026"),
    ("tech", "Priya Nair", "technician", "Tech@2026"),
]


def seed_database(db: DatabaseManager, *, as_of: date | None = None) -> dict[str, Any]:
    """Populate initial staff accounts, donors, camps, units, and requests if DB is empty."""
    db.initialize()
    ref = as_of or date.today()

    with db.transaction() as conn:
        existing_users = conn.execute("SELECT COUNT(*) AS cnt FROM users").fetchone()
        if existing_users and int(existing_users["cnt"]) > 0:
            return {"seeded": False, "reason": "Database already contains user records."}

        users_by_name: dict[str, dict[str, Any]] = {}
        for username, full_name, role, raw_pw in DEMO_USERS:
            user = repo.create_user(
                conn,
                username=username,
                full_name=full_name,
                role=role,
                password_hash=hash_password(raw_pw),
            )
            users_by_name[username] = user

        admin_user = users_by_name["admin"]
        coord_user = users_by_name["coordinator"]
        tech_user = users_by_name["tech"]

        camps_spec = [
            {
                "name": "Metro Central University Blood Drive",
                "location": "Student Union Hall B",
                "city": "Springfield",
                "organizer": "Red Cross Campus Chapter",
                "camp_date": (ref - timedelta(days=12)).isoformat(),
                "target_units": 60,
                "status": "Completed",
                "notes": "Annual spring drive with high first-time donor turnout.",
            },
            {
                "name": "Riverside Tech Park Community Camp",
                "location": "Tower 3 Atrium",
                "city": "Riverside",
                "organizer": "Riverside Health Alliance",
                "camp_date": ref.isoformat(),
                "target_units": 45,
                "status": "Active",
                "notes": "Walk-in apheresis and whole blood collection stations open.",
            },
            {
                "name": "Westside Civic Center Donation Day",
                "location": "Main Auditorium",
                "city": "Oakdale",
                "organizer": "Civic Rotary Club",
                "camp_date": (ref + timedelta(days=8)).isoformat(),
                "target_units": 50,
                "status": "Planned",
                "notes": "Mobile refrigerator unit scheduled for 08:30 arrival.",
            },
        ]
        camps = [repo.create_camp(conn, spec) for spec in camps_spec]

        donors_spec = [
            ("Maya Lin", "O-", "1994-03-18", "Female", "+1-555-0101", "maya.lin@example.org", "Springfield", 62.5, 13.6, 84, None, None),
            ("Daniel Brooks", "O+", "1989-11-04", "Male", "+1-555-0102", "d.brooks@example.org", "Springfield", 79.0, 15.1, 110, None, None),
            ("Aarav Sharma", "A+", "1992-07-22", "Male", "+1-555-0103", "aarav.s@example.org", "Riverside", 73.2, 14.8, 14, None, None),
            ("Sofia Alvarez", "A-", "1997-01-30", "Female", "+1-555-0104", "sofia.a@example.org", "Oakdale", 58.4, 13.1, None, None, None),
            ("Liam O'Connor", "B+", "1985-06-11", "Male", "+1-555-0105", "liam.oc@example.org", "Springfield", 84.0, 14.9, 95, None, None),
            ("Nadia Hassan", "B-", "1995-09-19", "Female", "+1-555-0106", "nadia.h@example.org", "Riverside", 60.0, 13.4, 68, None, None),
            ("Ethan Cole", "AB+", "1991-04-02", "Male", "+1-555-0107", "ethan.c@example.org", "Oakdale", 77.5, 14.4, 120, None, None),
            ("Hannah Kim", "AB-", "1998-12-12", "Female", "+1-555-0108", "hannah.k@example.org", "Springfield", 56.8, 12.9, None, 12, "Recent dental antibiotic course"),
            ("Victor Mensah", "O-", "1987-08-25", "Male", "+1-555-0109", "victor.m@example.org", "Riverside", 81.2, 15.3, 72, None, None),
            ("Chloe Bennett", "A+", "1993-02-14", "Female", "+1-555-0110", "chloe.b@example.org", "Springfield", 64.0, 13.7, 90, None, None),
            ("Noah Sterling", "O+", "1990-05-09", "Male", "+1-555-0111", "noah.s@example.org", "Oakdale", 76.0, 14.5, 65, None, None),
            ("Grace Okafor", "B+", "1996-10-28", "Female", "+1-555-0112", "grace.o@example.org", "Riverside", 63.5, 13.9, 32, None, None),
        ]

        donors: list[dict[str, Any]] = []
        for idx, spec in enumerate(donors_spec):
            (
                name, bg, dob, gender, phone, email, city,
                wt, hb, last_days_ago, defer_days, defer_reason,
            ) = spec
            last_don = (ref - timedelta(days=last_days_ago)).isoformat() if last_days_ago is not None else None
            defer_until = (ref + timedelta(days=defer_days)).isoformat() if defer_days is not None else None
            donor = repo.create_donor(
                conn,
                {
                    "full_name": name,
                    "blood_group": bg,
                    "date_of_birth": dob,
                    "gender": gender,
                    "phone": phone,
                    "email": email,
                    "city": city,
                    "weight_kg": wt,
                    "hemoglobin_g_dl": hb,
                    "last_donation_date": last_don,
                    "medical_deferral_until": defer_until,
                    "deferral_reason": defer_reason,
                    "total_donations": 1 if last_don else 0,
                },
            )
            donors.append(donor)

        # Create historical donations & blood units (with varied screening, storage, and expiry)
        units_spec = [
            # (donor_idx, camp_idx, days_ago_collected, component, vol, screening, status, storage)
            (0, 0, 12, "Packed RBC", 300, "Cleared", "Available", "Main Bank - Fridge A1"),
            (8, 0, 12, "Packed RBC", 300, "Cleared", "Available", "Main Bank - Fridge A1"),
            (1, 0, 32, "Whole Blood", 450, "Cleared", "Available", "Main Bank - Fridge A2"),  # expires in 3 days!
            (9, 0, 12, "Whole Blood", 450, "Cleared", "Available", "Main Bank - Fridge B1"),
            (4, 0, 15, "Packed RBC", 300, "Cleared", "Available", "Main Bank - Fridge B2"),
            (5, 1, 2, "Platelets", 250, "Cleared", "Available", "Agitator Incubator 1"),  # expires in 3 days!
            (6, 1, 5, "Fresh Frozen Plasma", 220, "Cleared", "Available", "Ultra-Low Freezer F1"),
            (10, 1, 1, "Whole Blood", 450, "Pending", "Available", "Quarantine Fridge Q1"),
            (3, 1, 0, "Packed RBC", 300, "Pending", "Available", "Quarantine Fridge Q1"),
            (2, 0, 14, "Whole Blood", 450, "Reactive", "Discarded", "Biohazard Hold"),
        ]

        created_units: list[dict[str, Any]] = []
        for d_idx, c_idx, days_ago, comp, vol, scr, u_status, loc in units_spec:
            donor = donors[d_idx]
            collected_iso = (ref - timedelta(days=days_ago)).isoformat()
            donation = repo.create_donation(
                conn,
                {
                    "donor_id": donor["id"],
                    "camp_id": camps[c_idx]["id"],
                    "donation_date": collected_iso,
                    "component": comp,
                    "volume_ml": vol,
                    "hemoglobin_g_dl": donor["hemoglobin_g_dl"],
                    "bp_systolic": 118,
                    "bp_diastolic": 78,
                    "recorded_by": tech_user["id"],
                },
            )
            expiry_iso = compute_expiry_date(collected_iso, comp)
            unit = repo.create_blood_unit(
                conn,
                {
                    "donation_id": donation["id"],
                    "donor_id": donor["id"],
                    "blood_group": donor["blood_group"],
                    "component": comp,
                    "volume_ml": vol,
                    "collected_date": collected_iso,
                    "expiry_date": expiry_iso,
                    "screening_status": scr,
                    "status": u_status,
                    "storage_location": loc,
                },
            )
            created_units.append(unit)

        # Blood Requests
        req_emergency = repo.create_blood_request(
            conn,
            {
                "patient_name": "Case #8841 — Emergency Trauma",
                "hospital_name": "St. Jude Regional Trauma Center",
                "ward_or_department": "ER Bay 2",
                "blood_group": "O-",
                "component": "Packed RBC",
                "units_requested": 2,
                "urgency": "Emergency",
                "required_by_date": ref.isoformat(),
                "requested_by_contact": "+1-555-0191",
                "notes": "Cross-match prioritized immediately.",
                "created_by": coord_user["id"],
            },
        )
        repo.create_blood_request(
            conn,
            {
                "patient_name": "Case #8845 — Orthopedic Surgery",
                "hospital_name": "Springfield Memorial Hospital",
                "ward_or_department": "Surgical Suite 4",
                "blood_group": "A+",
                "component": "Whole Blood",
                "units_requested": 2,
                "urgency": "Urgent",
                "required_by_date": (ref + timedelta(days=1)).isoformat(),
                "requested_by_contact": "+1-555-0194",
                "created_by": coord_user["id"],
            },
        )
        repo.create_blood_request(
            conn,
            {
                "patient_name": "Case #8850 — Coagulation Support",
                "hospital_name": "Oakdale Medical Institute",
                "ward_or_department": "Hematology ICU",
                "blood_group": "AB+",
                "component": "Fresh Frozen Plasma",
                "units_requested": 1,
                "urgency": "Routine",
                "required_by_date": (ref + timedelta(days=3)).isoformat(),
                "requested_by_contact": "+1-555-0197",
                "created_by": coord_user["id"],
            },
        )

        # Create one already-fulfilled request for historical completeness
        fulfilled_req = repo.create_blood_request(
            conn,
            {
                "patient_name": "Case #8812 — Scheduled Cardiac",
                "hospital_name": "Riverside Heart Institute",
                "ward_or_department": "CTICU",
                "blood_group": "B+",
                "component": "Packed RBC",
                "units_requested": 1,
                "urgency": "Routine",
                "required_by_date": (ref - timedelta(days=2)).isoformat(),
                "created_by": coord_user["id"],
            },
        )
        # Issue a dedicated cleared B+ Packed RBC unit to that fulfilled request
        hist_date = (ref - timedelta(days=10)).isoformat()
        hist_don = repo.create_donation(
            conn,
            {
                "donor_id": donors[4]["id"],
                "camp_id": camps[0]["id"],
                "donation_date": hist_date,
                "component": "Packed RBC",
                "volume_ml": 300,
                "hemoglobin_g_dl": 14.9,
                "recorded_by": tech_user["id"],
            },
        )
        hist_unit = repo.create_blood_unit(
            conn,
            {
                "donation_id": hist_don["id"],
                "donor_id": donors[4]["id"],
                "blood_group": "B+",
                "component": "Packed RBC",
                "volume_ml": 300,
                "collected_date": hist_date,
                "expiry_date": compute_expiry_date(hist_date, "Packed RBC"),
                "screening_status": "Cleared",
                "status": "Issued",
                "storage_location": "Dispatched",
                "issued_to_request_id": fulfilled_req["id"],
                "issued_at": f"{(ref - timedelta(days=2)).isoformat()}T10:15:00Z",
            },
        )
        repo.update_blood_request(
            conn,
            fulfilled_req["id"],
            {"units_fulfilled": 1, "status": "Fulfilled"},
        )

        repo.add_audit_log(
            conn,
            actor_user_id=admin_user["id"],
            actor_username=admin_user["username"],
            action="SEED_DATABASE",
            entity_type="system",
            entity_id=None,
            summary=(
                f"Initialized demo dataset: {len(donors)} donors, {len(created_units) + 1} units, "
                f"{len(camps)} camps, open emergency {req_emergency['request_code']}"
            ),
        )
        repo.add_audit_log(
            conn,
            actor_user_id=coord_user["id"],
            actor_username=coord_user["username"],
            action="ISSUE_BLOOD_UNITS",
            entity_type="blood_request",
            entity_id=fulfilled_req["id"],
            summary=f"Issued {hist_unit['unit_code']} to {fulfilled_req['request_code']} (Fulfilled)",
        )

        return {
            "seeded": True,
            "users": len(DEMO_USERS),
            "donors": len(donors),
            "units": len(created_units) + 1,
            "camps": len(camps),
            "requests": 4,
        }
