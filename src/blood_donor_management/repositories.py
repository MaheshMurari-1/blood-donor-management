"""SQLite data access layer for Blood Donor Management."""

from __future__ import annotations

import sqlite3
from typing import Any

from .database import utc_now_iso


def _row_to_dict(row: sqlite3.Row | None) -> dict[str, Any] | None:
    return dict(row) if row is not None else None


def _next_sequential_code(
    conn: sqlite3.Connection,
    table: str,
    column: str,
    prefix: str,
) -> str:
    row = conn.execute(f"SELECT COALESCE(MAX(id), 0) AS max_id FROM {table}").fetchone()
    next_num = int(row["max_id"]) + 1
    candidate = f"{prefix}-{next_num:04d}"
    while conn.execute(
        f"SELECT 1 FROM {table} WHERE {column} = ?", (candidate,)
    ).fetchone():
        next_num += 1
        candidate = f"{prefix}-{next_num:04d}"
    return candidate


# --- Users ---

def get_user_by_username(conn: sqlite3.Connection, username: str) -> dict[str, Any] | None:
    row = conn.execute(
        "SELECT * FROM users WHERE LOWER(username) = LOWER(?)", (username.strip(),)
    ).fetchone()
    return _row_to_dict(row)


def get_user_by_id(conn: sqlite3.Connection, user_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    return _row_to_dict(row)


def list_users(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT id, username, full_name, role, is_active, created_at FROM users ORDER BY id ASC"
    ).fetchall()
    return [dict(r) for r in rows]


def create_user(
    conn: sqlite3.Connection,
    *,
    username: str,
    full_name: str,
    role: str,
    password_hash: str,
    is_active: bool = True,
) -> dict[str, Any]:
    now = utc_now_iso()
    cur = conn.execute(
        """
        INSERT INTO users (username, full_name, role, password_hash, is_active, created_at)
        VALUES (?, ?, ?, ?, ?, ?)
        """,
        (username.strip(), full_name.strip(), role, password_hash, int(is_active), now),
    )
    return get_user_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


# --- Donors ---

def list_donors(
    conn: sqlite3.Connection,
    *,
    query: str | None = None,
    blood_group: str | None = None,
    city: str | None = None,
    include_inactive: bool = False,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []

    if not include_inactive:
        clauses.append("is_active = 1")
    if blood_group:
        clauses.append("blood_group = ?")
        params.append(blood_group)
    if city:
        clauses.append("LOWER(city) = LOWER(?)")
        params.append(city.strip())
    if query:
        like = f"%{query.strip()}%"
        clauses.append(
            "(full_name LIKE ? OR donor_code LIKE ? OR phone LIKE ? OR city LIKE ? OR COALESCE(email, '') LIKE ?)"
        )
        params.extend([like, like, like, like, like])

    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"SELECT * FROM donors {where_sql} ORDER BY id DESC",
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_donor_by_id(conn: sqlite3.Connection, donor_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM donors WHERE id = ?", (donor_id,)).fetchone()
    return _row_to_dict(row)


def create_donor(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    code = data.get("donor_code") or _next_sequential_code(conn, "donors", "donor_code", "DNR")
    cur = conn.execute(
        """
        INSERT INTO donors (
            donor_code, full_name, blood_group, date_of_birth, gender,
            phone, email, city, address, weight_kg, hemoglobin_g_dl,
            last_donation_date, medical_deferral_until, deferral_reason,
            total_donations, is_active, notes, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            data["full_name"].strip(),
            data["blood_group"],
            data["date_of_birth"],
            data["gender"],
            data["phone"].strip(),
            data.get("email"),
            data["city"].strip(),
            data.get("address"),
            float(data["weight_kg"]),
            float(data["hemoglobin_g_dl"]) if data.get("hemoglobin_g_dl") is not None else None,
            data.get("last_donation_date"),
            data.get("medical_deferral_until"),
            data.get("deferral_reason"),
            int(data.get("total_donations", 0)),
            int(bool(data.get("is_active", True))),
            data.get("notes"),
            now,
            now,
        ),
    )
    return get_donor_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_donor(conn: sqlite3.Connection, donor_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    if not fields:
        return get_donor_by_id(conn, donor_id)
    allowed = {
        "full_name",
        "blood_group",
        "date_of_birth",
        "gender",
        "phone",
        "email",
        "city",
        "address",
        "weight_kg",
        "hemoglobin_g_dl",
        "last_donation_date",
        "medical_deferral_until",
        "deferral_reason",
        "total_donations",
        "is_active",
        "notes",
    }
    updates: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key} = ?")
        if key == "is_active":
            params.append(int(bool(value)))
        elif key in ("full_name", "phone", "city") and isinstance(value, str):
            params.append(value.strip())
        else:
            params.append(value)

    if not updates:
        return get_donor_by_id(conn, donor_id)

    updates.append("updated_at = ?")
    params.append(utc_now_iso())
    params.append(donor_id)
    conn.execute(f"UPDATE donors SET {', '.join(updates)} WHERE id = ?", params)
    return get_donor_by_id(conn, donor_id)


# --- Camps ---

def list_camps(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT c.*, COUNT(d.id) AS collected_units
        FROM camps c
        LEFT JOIN donations d ON d.camp_id = c.id
        GROUP BY c.id
        ORDER BY c.camp_date DESC, c.id DESC
        """
    ).fetchall()
    return [dict(r) for r in rows]


def get_camp_by_id(conn: sqlite3.Connection, camp_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT c.*, COUNT(d.id) AS collected_units
        FROM camps c
        LEFT JOIN donations d ON d.camp_id = c.id
        WHERE c.id = ?
        GROUP BY c.id
        """,
        (camp_id,),
    ).fetchone()
    return _row_to_dict(row)


def create_camp(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    year = str(data["camp_date"])[:4]
    code = data.get("camp_code") or _next_sequential_code(conn, "camps", "camp_code", f"CMP-{year}")
    cur = conn.execute(
        """
        INSERT INTO camps (
            camp_code, name, location, city, organizer, camp_date,
            target_units, status, notes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            data["name"].strip(),
            data["location"].strip(),
            data["city"].strip(),
            data["organizer"].strip(),
            data["camp_date"],
            int(data.get("target_units", 50)),
            data.get("status", "Planned"),
            data.get("notes"),
            now,
        ),
    )
    return get_camp_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_camp(conn: sqlite3.Connection, camp_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {"name", "location", "city", "organizer", "camp_date", "target_units", "status", "notes"}
    updates: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key} = ?")
        params.append(value.strip() if isinstance(value, str) and key in {"name", "location", "city", "organizer"} else value)
    if not updates:
        return get_camp_by_id(conn, camp_id)
    params.append(camp_id)
    conn.execute(f"UPDATE camps SET {', '.join(updates)} WHERE id = ?", params)
    return get_camp_by_id(conn, camp_id)


# --- Donations & Blood Units ---

def list_donations(
    conn: sqlite3.Connection,
    *,
    donor_id: int | None = None,
    camp_id: int | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if donor_id is not None:
        clauses.append("d.donor_id = ?")
        params.append(donor_id)
    if camp_id is not None:
        clauses.append("d.camp_id = ?")
        params.append(camp_id)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT d.*, dn.full_name AS donor_name, dn.donor_code, dn.blood_group,
               c.name AS camp_name, u.unit_code, u.screening_status, u.status AS unit_status
        FROM donations d
        JOIN donors dn ON dn.id = d.donor_id
        LEFT JOIN camps c ON c.id = d.camp_id
        LEFT JOIN blood_units u ON u.donation_id = d.id
        {where_sql}
        ORDER BY d.donation_date DESC, d.id DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def create_donation(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    year = str(data["donation_date"])[:4]
    code = data.get("donation_code") or _next_sequential_code(
        conn, "donations", "donation_code", f"DON-{year}"
    )
    cur = conn.execute(
        """
        INSERT INTO donations (
            donation_code, donor_id, camp_id, donation_date, component,
            volume_ml, hemoglobin_g_dl, bp_systolic, bp_diastolic,
            recorded_by, notes, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            int(data["donor_id"]),
            data.get("camp_id"),
            data["donation_date"],
            data["component"],
            int(data["volume_ml"]),
            float(data["hemoglobin_g_dl"]),
            data.get("bp_systolic"),
            data.get("bp_diastolic"),
            data.get("recorded_by"),
            data.get("notes"),
            now,
        ),
    )
    row = conn.execute("SELECT * FROM donations WHERE id = ?", (int(cur.lastrowid),)).fetchone()
    return dict(row)  # type: ignore[arg-type]


def list_blood_units(
    conn: sqlite3.Connection,
    *,
    blood_group: str | None = None,
    component: str | None = None,
    status: str | None = None,
    screening_status: str | None = None,
    expiring_before: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if blood_group:
        clauses.append("u.blood_group = ?")
        params.append(blood_group)
    if component:
        clauses.append("u.component = ?")
        params.append(component)
    if status:
        clauses.append("u.status = ?")
        params.append(status)
    if screening_status:
        clauses.append("u.screening_status = ?")
        params.append(screening_status)
    if expiring_before:
        clauses.append("u.expiry_date <= ? AND u.status IN ('Available', 'Reserved')")
        params.append(expiring_before)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT u.*, d.full_name AS donor_name, d.donor_code,
               r.request_code AS issued_request_code, r.hospital_name AS issued_hospital
        FROM blood_units u
        JOIN donors d ON d.id = u.donor_id
        LEFT JOIN blood_requests r ON r.id = u.issued_to_request_id
        {where_sql}
        ORDER BY u.expiry_date ASC, u.id DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_blood_unit_by_id(conn: sqlite3.Connection, unit_id: int) -> dict[str, Any] | None:
    row = conn.execute(
        """
        SELECT u.*, d.full_name AS donor_name, d.donor_code
        FROM blood_units u
        JOIN donors d ON d.id = u.donor_id
        WHERE u.id = ?
        """,
        (unit_id,),
    ).fetchone()
    return _row_to_dict(row)


def create_blood_unit(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    year = str(data["collected_date"])[:4]
    code = data.get("unit_code") or _next_sequential_code(
        conn, "blood_units", "unit_code", f"BAG-{year}"
    )
    cur = conn.execute(
        """
        INSERT INTO blood_units (
            unit_code, donation_id, donor_id, blood_group, component,
            volume_ml, collected_date, expiry_date, screening_status,
            status, storage_location, issued_to_request_id, issued_at,
            created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            int(data["donation_id"]),
            int(data["donor_id"]),
            data["blood_group"],
            data["component"],
            int(data["volume_ml"]),
            data["collected_date"],
            data["expiry_date"],
            data.get("screening_status", "Pending"),
            data.get("status", "Available"),
            data.get("storage_location", "Main Bank - Fridge A"),
            data.get("issued_to_request_id"),
            data.get("issued_at"),
            now,
            now,
        ),
    )
    return get_blood_unit_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_blood_unit(conn: sqlite3.Connection, unit_id: int, fields: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "screening_status",
        "status",
        "storage_location",
        "issued_to_request_id",
        "issued_at",
    }
    updates: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key} = ?")
        params.append(value)
    if not updates:
        return get_blood_unit_by_id(conn, unit_id)
    updates.append("updated_at = ?")
    params.append(utc_now_iso())
    params.append(unit_id)
    conn.execute(f"UPDATE blood_units SET {', '.join(updates)} WHERE id = ?", params)
    return get_blood_unit_by_id(conn, unit_id)


def mark_expired_units(conn: sqlite3.Connection, as_of_date: str) -> list[dict[str, Any]]:
    rows = conn.execute(
        """
        SELECT id, unit_code, blood_group, component, expiry_date
        FROM blood_units
        WHERE status IN ('Available', 'Reserved') AND expiry_date < ?
        """,
        (as_of_date,),
    ).fetchall()
    if not rows:
        return []
    now = utc_now_iso()
    ids = [int(r["id"]) for r in rows]
    placeholders = ",".join("?" for _ in ids)
    conn.execute(
        f"UPDATE blood_units SET status = 'Expired', updated_at = ? WHERE id IN ({placeholders})",
        [now, *ids],
    )
    return [dict(r) for r in rows]


# --- Blood Requests ---

def list_blood_requests(
    conn: sqlite3.Connection,
    *,
    status: str | None = None,
    urgency: str | None = None,
    blood_group: str | None = None,
) -> list[dict[str, Any]]:
    clauses: list[str] = []
    params: list[Any] = []
    if status:
        clauses.append("status = ?")
        params.append(status)
    if urgency:
        clauses.append("urgency = ?")
        params.append(urgency)
    if blood_group:
        clauses.append("blood_group = ?")
        params.append(blood_group)
    where_sql = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    rows = conn.execute(
        f"""
        SELECT * FROM blood_requests
        {where_sql}
        ORDER BY
            CASE status WHEN 'Pending' THEN 1 WHEN 'Partially Fulfilled' THEN 2 WHEN 'Fulfilled' THEN 3 ELSE 4 END,
            CASE urgency WHEN 'Emergency' THEN 1 WHEN 'Urgent' THEN 2 ELSE 3 END,
            required_by_date ASC,
            id DESC
        """,
        params,
    ).fetchall()
    return [dict(r) for r in rows]


def get_blood_request_by_id(conn: sqlite3.Connection, request_id: int) -> dict[str, Any] | None:
    row = conn.execute("SELECT * FROM blood_requests WHERE id = ?", (request_id,)).fetchone()
    return _row_to_dict(row)


def create_blood_request(conn: sqlite3.Connection, data: dict[str, Any]) -> dict[str, Any]:
    now = utc_now_iso()
    year = str(data["required_by_date"])[:4]
    code = data.get("request_code") or _next_sequential_code(
        conn, "blood_requests", "request_code", f"REQ-{year}"
    )
    cur = conn.execute(
        """
        INSERT INTO blood_requests (
            request_code, patient_name, hospital_name, ward_or_department,
            blood_group, component, units_requested, units_fulfilled,
            urgency, required_by_date, status, requested_by_contact,
            notes, created_by, created_at, updated_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            code,
            data["patient_name"].strip(),
            data["hospital_name"].strip(),
            data.get("ward_or_department"),
            data["blood_group"],
            data["component"],
            int(data["units_requested"]),
            0,
            data.get("urgency", "Routine"),
            data["required_by_date"],
            "Pending",
            data.get("requested_by_contact"),
            data.get("notes"),
            data.get("created_by"),
            now,
            now,
        ),
    )
    return get_blood_request_by_id(conn, int(cur.lastrowid))  # type: ignore[return-value]


def update_blood_request(
    conn: sqlite3.Connection, request_id: int, fields: dict[str, Any]
) -> dict[str, Any] | None:
    allowed = {"units_fulfilled", "status", "urgency", "notes", "required_by_date"}
    updates: list[str] = []
    params: list[Any] = []
    for key, value in fields.items():
        if key not in allowed:
            continue
        updates.append(f"{key} = ?")
        params.append(value)
    if not updates:
        return get_blood_request_by_id(conn, request_id)
    updates.append("updated_at = ?")
    params.append(utc_now_iso())
    params.append(request_id)
    conn.execute(f"UPDATE blood_requests SET {', '.join(updates)} WHERE id = ?", params)
    return get_blood_request_by_id(conn, request_id)


# --- Audit Logs ---

def add_audit_log(
    conn: sqlite3.Connection,
    *,
    actor_user_id: int | None,
    actor_username: str,
    action: str,
    entity_type: str,
    entity_id: int | None,
    summary: str,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (
            actor_user_id, actor_username, action, entity_type, entity_id, summary, created_at
        ) VALUES (?, ?, ?, ?, ?, ?, ?)
        """,
        (actor_user_id, actor_username, action, entity_type, entity_id, summary, utc_now_iso()),
    )


def list_audit_logs(conn: sqlite3.Connection, limit: int = 50) -> list[dict[str, Any]]:
    rows = conn.execute(
        "SELECT * FROM audit_logs ORDER BY id DESC LIMIT ?", (max(1, min(limit, 500)),)
    ).fetchall()
    return [dict(r) for r in rows]
