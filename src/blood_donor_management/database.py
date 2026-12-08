"""SQLite database schema, connection management, and transaction support."""

from __future__ import annotations

import secrets
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Iterator

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS system_settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin', 'coordinator', 'technician')),
    password_hash TEXT NOT NULL,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS donors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donor_code TEXT NOT NULL UNIQUE,
    full_name TEXT NOT NULL,
    blood_group TEXT NOT NULL CHECK (
        blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')
    ),
    date_of_birth TEXT NOT NULL,
    gender TEXT NOT NULL CHECK (gender IN ('Female', 'Male', 'Other')),
    phone TEXT NOT NULL,
    email TEXT,
    city TEXT NOT NULL,
    address TEXT,
    weight_kg REAL NOT NULL,
    hemoglobin_g_dl REAL,
    last_donation_date TEXT,
    medical_deferral_until TEXT,
    deferral_reason TEXT,
    total_donations INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    notes TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS camps (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    camp_code TEXT NOT NULL UNIQUE,
    name TEXT NOT NULL,
    location TEXT NOT NULL,
    city TEXT NOT NULL,
    organizer TEXT NOT NULL,
    camp_date TEXT NOT NULL,
    target_units INTEGER NOT NULL DEFAULT 50 CHECK (target_units > 0),
    status TEXT NOT NULL CHECK (status IN ('Planned', 'Active', 'Completed', 'Cancelled')),
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS donations (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    donation_code TEXT NOT NULL UNIQUE,
    donor_id INTEGER NOT NULL REFERENCES donors(id) ON DELETE RESTRICT,
    camp_id INTEGER REFERENCES camps(id) ON DELETE SET NULL,
    donation_date TEXT NOT NULL,
    component TEXT NOT NULL CHECK (
        component IN ('Whole Blood', 'Packed RBC', 'Platelets', 'Fresh Frozen Plasma')
    ),
    volume_ml INTEGER NOT NULL CHECK (volume_ml > 0),
    hemoglobin_g_dl REAL NOT NULL,
    bp_systolic INTEGER,
    bp_diastolic INTEGER,
    recorded_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    notes TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blood_requests (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    request_code TEXT NOT NULL UNIQUE,
    patient_name TEXT NOT NULL,
    hospital_name TEXT NOT NULL,
    ward_or_department TEXT,
    blood_group TEXT NOT NULL CHECK (
        blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')
    ),
    component TEXT NOT NULL CHECK (
        component IN ('Whole Blood', 'Packed RBC', 'Platelets', 'Fresh Frozen Plasma')
    ),
    units_requested INTEGER NOT NULL CHECK (units_requested > 0),
    units_fulfilled INTEGER NOT NULL DEFAULT 0 CHECK (units_fulfilled >= 0),
    urgency TEXT NOT NULL CHECK (urgency IN ('Routine', 'Urgent', 'Emergency')),
    required_by_date TEXT NOT NULL,
    status TEXT NOT NULL CHECK (
        status IN ('Pending', 'Partially Fulfilled', 'Fulfilled', 'Cancelled')
    ),
    requested_by_contact TEXT,
    notes TEXT,
    created_by INTEGER REFERENCES users(id) ON DELETE SET NULL,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS blood_units (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    unit_code TEXT NOT NULL UNIQUE,
    donation_id INTEGER NOT NULL REFERENCES donations(id) ON DELETE CASCADE,
    donor_id INTEGER NOT NULL REFERENCES donors(id) ON DELETE RESTRICT,
    blood_group TEXT NOT NULL CHECK (
        blood_group IN ('A+', 'A-', 'B+', 'B-', 'AB+', 'AB-', 'O+', 'O-')
    ),
    component TEXT NOT NULL CHECK (
        component IN ('Whole Blood', 'Packed RBC', 'Platelets', 'Fresh Frozen Plasma')
    ),
    volume_ml INTEGER NOT NULL CHECK (volume_ml > 0),
    collected_date TEXT NOT NULL,
    expiry_date TEXT NOT NULL,
    screening_status TEXT NOT NULL CHECK (screening_status IN ('Pending', 'Cleared', 'Reactive')),
    status TEXT NOT NULL CHECK (
        status IN ('Available', 'Reserved', 'Issued', 'Expired', 'Discarded')
    ),
    storage_location TEXT NOT NULL DEFAULT 'Main Bank - Fridge A',
    issued_to_request_id INTEGER REFERENCES blood_requests(id) ON DELETE SET NULL,
    issued_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS audit_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    actor_user_id INTEGER REFERENCES users(id) ON DELETE SET NULL,
    actor_username TEXT NOT NULL,
    action TEXT NOT NULL,
    entity_type TEXT NOT NULL,
    entity_id INTEGER,
    summary TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_donors_blood_group ON donors(blood_group);
CREATE INDEX IF NOT EXISTS idx_donors_city ON donors(city);
CREATE INDEX IF NOT EXISTS idx_units_match ON blood_units(component, blood_group, status, screening_status, expiry_date);
CREATE INDEX IF NOT EXISTS idx_requests_status_urgency ON blood_requests(status, urgency, required_by_date);
CREATE INDEX IF NOT EXISTS idx_donations_donor ON donations(donor_id, donation_date);
CREATE INDEX IF NOT EXISTS idx_audit_created ON audit_logs(created_at DESC);
"""


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class DatabaseManager:
    """Manages SQLite connections, initialization, and ACID transactions."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)

    def connect(self) -> sqlite3.Connection:
        """Open a configured SQLite connection."""
        if str(self.db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        conn = sqlite3.connect(str(self.db_path), isolation_level=None)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys = ON;")
        conn.execute("PRAGMA busy_timeout = 5000;")
        return conn

    def initialize(self) -> None:
        """Create schema tables, indexes, and persistent secret key if absent."""
        conn = self.connect()
        try:
            if str(self.db_path) != ":memory:":
                conn.execute("PRAGMA journal_mode = WAL;")
            conn.executescript(SCHEMA_SQL)
            with self.transaction(conn):
                row = conn.execute(
                    "SELECT value FROM system_settings WHERE key = 'session_secret'"
                ).fetchone()
                if row is None:
                    conn.execute(
                        "INSERT INTO system_settings (key, value) VALUES (?, ?)",
                        ("session_secret", secrets.token_hex(32)),
                    )
        finally:
            conn.close()

    @contextmanager
    def connection(self) -> Iterator[sqlite3.Connection]:
        """Context manager for read-only or manually managed SQLite connections."""
        conn = self.connect()
        try:
            yield conn
        finally:
            conn.close()

    @contextmanager
    def transaction(self, existing_conn: sqlite3.Connection | None = None) -> Iterator[sqlite3.Connection]:
        """Run a write transaction with BEGIN IMMEDIATE and rollback on error."""
        owns_conn = existing_conn is None
        conn = existing_conn or self.connect()
        try:
            conn.execute("BEGIN IMMEDIATE;")
            yield conn
            conn.execute("COMMIT;")
        except Exception:
            if conn.in_transaction:
                conn.execute("ROLLBACK;")
            raise
        finally:
            if owns_conn:
                conn.close()

    def get_session_secret(self) -> str:
        """Fetch the persisted HMAC signing secret."""
        with self.connection() as conn:
            row = conn.execute(
                "SELECT value FROM system_settings WHERE key = 'session_secret'"
            ).fetchone()
            if row is None:
                raise RuntimeError("Database is not initialized: missing session_secret.")
            return str(row["value"])
