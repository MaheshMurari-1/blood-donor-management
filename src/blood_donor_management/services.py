"""Application service layer enforcing clinical validation, RBAC, and transactions."""

from __future__ import annotations

import csv
import io
from datetime import date, timedelta
from typing import Any

from . import repositories as repo
from .database import DatabaseManager, utc_now_iso
from .domain import (
    BLOOD_COMPONENTS,
    BLOOD_GROUPS,
    CAMP_STATUSES,
    DEFAULT_VOLUME_ML,
    GENDERS,
    REQUEST_URGENCIES,
    SCREENING_STATUSES,
    UNIT_STATUSES,
    USER_ROLES,
    assess_donor_eligibility,
    compute_expiry_date,
    get_compatible_donor_groups,
    is_unit_compatible,
    parse_iso_date,
    stock_health_level,
)
from .security import SessionUser, hash_password, verify_password


class ServiceError(Exception):
    """Base error mapped cleanly to HTTP status codes."""

    def __init__(
        self,
        message: str,
        status_code: int = 400,
        details: dict[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.message = message
        self.status_code = status_code
        self.details = details or {}


class ValidationError(ServiceError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, status_code=400, details=details)


class AuthenticationError(ServiceError):
    def __init__(self, message: str = "Authentication required.") -> None:
        super().__init__(message, status_code=401)


class AuthorizationError(ServiceError):
    def __init__(self, message: str = "Insufficient permissions for this action.") -> None:
        super().__init__(message, status_code=403)


class NotFoundError(ServiceError):
    def __init__(self, message: str) -> None:
        super().__init__(message, status_code=404)


class ConflictError(ServiceError):
    def __init__(self, message: str, details: dict[str, Any] | None = None) -> None:
        super().__init__(message, status_code=409, details=details)


def _require_non_empty_str(data: dict[str, Any], key: str, label: str) -> str:
    val = data.get(key)
    if not isinstance(val, str) or not val.strip():
        raise ValidationError(f"{label} is required.")
    return val.strip()


def _parse_optional_date(value: Any, label: str) -> str | None:
    if value is None or (isinstance(value, str) and not value.strip()):
        return None
    try:
        return parse_iso_date(str(value)).isoformat()
    except ValueError as exc:
        raise ValidationError(f"{label} must be a valid YYYY-MM-DD date.") from exc


def _parse_required_date(data: dict[str, Any], key: str, label: str) -> str:
    raw = data.get(key)
    if not raw or not str(raw).strip():
        raise ValidationError(f"{label} is required.")
    try:
        return parse_iso_date(str(raw)).isoformat()
    except ValueError as exc:
        raise ValidationError(f"{label} must be a valid YYYY-MM-DD date.") from exc


def _parse_float(value: Any, label: str, *, min_val: float, max_val: float) -> float:
    try:
        num = float(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{label} must be a valid number.") from exc
    if num < min_val or num > max_val:
        raise ValidationError(f"{label} must be between {min_val} and {max_val}.")
    return round(num, 2)


def _parse_int(value: Any, label: str, *, min_val: int, max_val: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError) as exc:
        raise ValidationError(f"{label} must be a valid integer.") from exc
    if num < min_val or num > max_val:
        raise ValidationError(f"{label} must be between {min_val} and {max_val}.")
    return num


def _require_roles(actor: SessionUser | None, allowed_roles: tuple[str, ...]) -> SessionUser:
    if actor is None:
        raise AuthenticationError()
    if actor.role not in allowed_roles:
        raise AuthorizationError(
            f"Role '{actor.role}' is not permitted to perform this action."
        )
    return actor


def _csv_safe(value: Any) -> Any:
    if isinstance(value, str) and value.startswith(("=", "+", "-", "@", "\t", "\r")):
        return f"'{value}"
    return value


class BloodBankService:
    """Orchestrates donor management, inventory, requests, camps, and audit logging."""

    def __init__(self, db: DatabaseManager) -> None:
        self.db = db

    # --- Auth & Users ---

    def authenticate_user(self, username: str, password: str) -> dict[str, Any]:
        if not username or not password:
            raise ValidationError("Username and password are required.")
        with self.db.connection() as conn:
            user = repo.get_user_by_username(conn, username)
            if not user or not user["is_active"]:
                raise AuthenticationError("Invalid username or password.")
            if not verify_password(password, user["password_hash"]):
                raise AuthenticationError("Invalid username or password.")
            return {
                "id": user["id"],
                "username": user["username"],
                "full_name": user["full_name"],
                "role": user["role"],
            }

    def create_staff_user(
        self,
        *,
        username: str,
        full_name: str,
        role: str,
        password: str,
        actor: SessionUser | None = None,
    ) -> dict[str, Any]:
        if actor is not None:
            _require_roles(actor, ("admin",))
        if role not in USER_ROLES:
            raise ValidationError(f"Role must be one of: {', '.join(USER_ROLES)}.")
        username_clean = username.strip()
        if len(username_clean) < 3:
            raise ValidationError("Username must be at least 3 characters.")
        pw_hash = hash_password(password)
        with self.db.transaction() as conn:
            if repo.get_user_by_username(conn, username_clean):
                raise ConflictError(f"Username '{username_clean}' already exists.")
            user = repo.create_user(
                conn,
                username=username_clean,
                full_name=full_name,
                role=role,
                password_hash=pw_hash,
            )
            if actor is not None:
                repo.add_audit_log(
                    conn,
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    action="CREATE_USER",
                    entity_type="user",
                    entity_id=user["id"],
                    summary=f"Created staff account '{user['username']}' ({user['role']})",
                )
            return {
                "id": user["id"],
                "username": user["username"],
                "full_name": user["full_name"],
                "role": user["role"],
                "is_active": bool(user["is_active"]),
                "created_at": user["created_at"],
            }

    # --- Donors ---

    @staticmethod
    def _enrich_donor(donor: dict[str, Any], as_of: date | None = None) -> dict[str, Any]:
        eligibility = assess_donor_eligibility(
            date_of_birth=donor["date_of_birth"],
            weight_kg=float(donor["weight_kg"]),
            hemoglobin_g_dl=donor.get("hemoglobin_g_dl"),
            last_donation_date=donor.get("last_donation_date"),
            medical_deferral_until=donor.get("medical_deferral_until"),
            deferral_reason=donor.get("deferral_reason"),
            is_active=bool(donor["is_active"]),
            as_of=as_of,
        )
        enriched = dict(donor)
        enriched["is_active"] = bool(donor["is_active"])
        enriched["eligibility"] = eligibility.to_dict()
        return enriched

    def list_donors(
        self,
        *,
        query: str | None = None,
        blood_group: str | None = None,
        city: str | None = None,
        eligible_only: str | None = None,
        include_inactive: bool = False,
        as_of: date | None = None,
    ) -> list[dict[str, Any]]:
        if blood_group and blood_group not in BLOOD_GROUPS:
            raise ValidationError(f"Invalid blood group filter: {blood_group}")
        with self.db.connection() as conn:
            donors = repo.list_donors(
                conn,
                query=query,
                blood_group=blood_group,
                city=city,
                include_inactive=include_inactive,
            )
        enriched = [self._enrich_donor(d, as_of=as_of) for d in donors]
        if eligible_only == "true":
            enriched = [d for d in enriched if d["eligibility"]["eligible"]]
        elif eligible_only == "false":
            enriched = [d for d in enriched if not d["eligibility"]["eligible"]]
        return enriched

    def get_donor_detail(self, donor_id: int, as_of: date | None = None) -> dict[str, Any]:
        with self.db.connection() as conn:
            donor = repo.get_donor_by_id(conn, donor_id)
            if not donor:
                raise NotFoundError(f"Donor #{donor_id} not found.")
            donations = repo.list_donations(conn, donor_id=donor_id)
        enriched = self._enrich_donor(donor, as_of=as_of)
        enriched["donations"] = donations
        return enriched

    def register_donor(self, payload: dict[str, Any], actor: SessionUser) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator", "technician"))
        full_name = _require_non_empty_str(payload, "full_name", "Full name")
        blood_group = _require_non_empty_str(payload, "blood_group", "Blood group")
        if blood_group not in BLOOD_GROUPS:
            raise ValidationError(f"Blood group must be one of: {', '.join(BLOOD_GROUPS)}.")

        dob = _parse_required_date(payload, "date_of_birth", "Date of birth")
        if parse_iso_date(dob) > date.today():
            raise ValidationError("Date of birth cannot be in the future.")

        gender = _require_non_empty_str(payload, "gender", "Gender")
        if gender not in GENDERS:
            raise ValidationError(f"Gender must be one of: {', '.join(GENDERS)}.")

        phone = _require_non_empty_str(payload, "phone", "Phone number")
        city = _require_non_empty_str(payload, "city", "City")
        weight_kg = _parse_float(payload.get("weight_kg"), "Weight (kg)", min_val=20.0, max_val=300.0)

        hb_raw = payload.get("hemoglobin_g_dl")
        hb_val = (
            _parse_float(hb_raw, "Hemoglobin (g/dL)", min_val=4.0, max_val=22.0)
            if hb_raw is not None and str(hb_raw).strip() != ""
            else None
        )
        last_donation_date = _parse_optional_date(
            payload.get("last_donation_date"), "Last donation date"
        )
        if last_donation_date and parse_iso_date(last_donation_date) > date.today():
            raise ValidationError("Last donation date cannot be in the future.")

        medical_deferral_until = _parse_optional_date(
            payload.get("medical_deferral_until"), "Medical deferral until"
        )

        with self.db.transaction() as conn:
            created = repo.create_donor(
                conn,
                {
                    "full_name": full_name,
                    "blood_group": blood_group,
                    "date_of_birth": dob,
                    "gender": gender,
                    "phone": phone,
                    "email": (payload.get("email") or "").strip() or None,
                    "city": city,
                    "address": (payload.get("address") or "").strip() or None,
                    "weight_kg": weight_kg,
                    "hemoglobin_g_dl": hb_val,
                    "last_donation_date": last_donation_date,
                    "medical_deferral_until": medical_deferral_until,
                    "deferral_reason": (payload.get("deferral_reason") or "").strip() or None,
                    "notes": (payload.get("notes") or "").strip() or None,
                    "is_active": payload.get("is_active", True),
                },
            )
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="REGISTER_DONOR",
                entity_type="donor",
                entity_id=created["id"],
                summary=f"Registered donor {created['donor_code']} ({created['full_name']}, {created['blood_group']})",
            )
            return self._enrich_donor(created)

    def update_donor(
        self, donor_id: int, payload: dict[str, Any], actor: SessionUser
    ) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator", "technician"))
        updates: dict[str, Any] = {}
        if "full_name" in payload:
            updates["full_name"] = _require_non_empty_str(payload, "full_name", "Full name")
        if "blood_group" in payload:
            bg = _require_non_empty_str(payload, "blood_group", "Blood group")
            if bg not in BLOOD_GROUPS:
                raise ValidationError(f"Blood group must be one of: {', '.join(BLOOD_GROUPS)}.")
            updates["blood_group"] = bg
        if "date_of_birth" in payload:
            dob = _parse_required_date(payload, "date_of_birth", "Date of birth")
            if parse_iso_date(dob) > date.today():
                raise ValidationError("Date of birth cannot be in the future.")
            updates["date_of_birth"] = dob
        if "gender" in payload:
            gender = _require_non_empty_str(payload, "gender", "Gender")
            if gender not in GENDERS:
                raise ValidationError(f"Gender must be one of: {', '.join(GENDERS)}.")
            updates["gender"] = gender
        if "phone" in payload:
            updates["phone"] = _require_non_empty_str(payload, "phone", "Phone")
        if "city" in payload:
            updates["city"] = _require_non_empty_str(payload, "city", "City")
        if "email" in payload:
            updates["email"] = (payload.get("email") or "").strip() or None
        if "address" in payload:
            updates["address"] = (payload.get("address") or "").strip() or None
        if "weight_kg" in payload:
            updates["weight_kg"] = _parse_float(
                payload.get("weight_kg"), "Weight (kg)", min_val=20.0, max_val=300.0
            )
        if "hemoglobin_g_dl" in payload:
            hb_raw = payload.get("hemoglobin_g_dl")
            updates["hemoglobin_g_dl"] = (
                _parse_float(hb_raw, "Hemoglobin (g/dL)", min_val=4.0, max_val=22.0)
                if hb_raw is not None and str(hb_raw).strip() != ""
                else None
            )
        if "last_donation_date" in payload:
            ld = _parse_optional_date(payload.get("last_donation_date"), "Last donation date")
            if ld and parse_iso_date(ld) > date.today():
                raise ValidationError("Last donation date cannot be in the future.")
            updates["last_donation_date"] = ld
        if "medical_deferral_until" in payload:
            updates["medical_deferral_until"] = _parse_optional_date(
                payload.get("medical_deferral_until"), "Medical deferral until"
            )
        if "deferral_reason" in payload:
            updates["deferral_reason"] = (payload.get("deferral_reason") or "").strip() or None
        if "notes" in payload:
            updates["notes"] = (payload.get("notes") or "").strip() or None
        if "is_active" in payload:
            if actor.role != "admin" and not bool(payload["is_active"]):
                raise AuthorizationError("Only administrators may deactivate donor records.")
            updates["is_active"] = bool(payload["is_active"])

        with self.db.transaction() as conn:
            existing = repo.get_donor_by_id(conn, donor_id)
            if not existing:
                raise NotFoundError(f"Donor #{donor_id} not found.")
            updated = repo.update_donor(conn, donor_id, updates)
            assert updated is not None
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="UPDATE_DONOR",
                entity_type="donor",
                entity_id=donor_id,
                summary=f"Updated profile for {updated['donor_code']} ({updated['full_name']})",
            )
            return self._enrich_donor(updated)

    # --- Donations & Blood Units ---

    def list_donations(
        self, *, donor_id: int | None = None, camp_id: int | None = None
    ) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            return repo.list_donations(conn, donor_id=donor_id, camp_id=camp_id)

    def record_donation(self, payload: dict[str, Any], actor: SessionUser) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator", "technician"))
        donor_id = _parse_int(payload.get("donor_id"), "Donor ID", min_val=1, max_val=10_000_000)
        component = _require_non_empty_str(payload, "component", "Blood component")
        if component not in BLOOD_COMPONENTS:
            raise ValidationError(
                f"Component must be one of: {', '.join(BLOOD_COMPONENTS)}."
            )

        donation_date_str = _parse_required_date(payload, "donation_date", "Donation date")
        donation_dt = parse_iso_date(donation_date_str)
        if donation_dt > date.today():
            raise ValidationError("Donation date cannot be in the future.")

        default_vol = DEFAULT_VOLUME_ML[component]
        volume_ml = _parse_int(
            payload.get("volume_ml", default_vol), "Volume (mL)", min_val=100, max_val=600
        )
        hemoglobin = _parse_float(
            payload.get("hemoglobin_g_dl"), "Hemoglobin (g/dL)", min_val=4.0, max_val=22.0
        )
        bp_sys = (
            _parse_int(payload.get("bp_systolic"), "Systolic BP", min_val=70, max_val=240)
            if payload.get("bp_systolic") not in (None, "")
            else None
        )
        bp_dia = (
            _parse_int(payload.get("bp_diastolic"), "Diastolic BP", min_val=40, max_val=150)
            if payload.get("bp_diastolic") not in (None, "")
            else None
        )
        camp_id = (
            _parse_int(payload.get("camp_id"), "Camp ID", min_val=1, max_val=10_000_000)
            if payload.get("camp_id") not in (None, "")
            else None
        )
        screening_status = payload.get("screening_status") or "Pending"
        if screening_status not in ("Pending", "Cleared"):
            raise ValidationError("Initial screening status must be Pending or Cleared.")
        if screening_status == "Cleared" and actor.role not in ("admin", "technician"):
            raise AuthorizationError("Only lab technicians or admins may clear unit screening.")
        storage_location = (payload.get("storage_location") or "").strip() or "Main Bank - Fridge A"

        with self.db.transaction() as conn:
            donor = repo.get_donor_by_id(conn, donor_id)
            if not donor:
                raise NotFoundError(f"Donor #{donor_id} not found.")
            if camp_id is not None:
                camp = repo.get_camp_by_id(conn, camp_id)
                if not camp:
                    raise NotFoundError(f"Donation camp #{camp_id} not found.")
                if camp["status"] == "Cancelled":
                    raise ConflictError("Cannot record donation against a cancelled camp.")

            eligibility = assess_donor_eligibility(
                date_of_birth=donor["date_of_birth"],
                weight_kg=float(donor["weight_kg"]),
                hemoglobin_g_dl=hemoglobin,
                last_donation_date=donor.get("last_donation_date"),
                medical_deferral_until=donor.get("medical_deferral_until"),
                deferral_reason=donor.get("deferral_reason"),
                is_active=bool(donor["is_active"]),
                as_of=donation_dt,
            )
            if not eligibility.eligible:
                raise ConflictError(
                    "Donor is not eligible to donate: " + "; ".join(eligibility.reasons),
                    details={"eligibility": eligibility.to_dict()},
                )

            donation = repo.create_donation(
                conn,
                {
                    "donor_id": donor_id,
                    "camp_id": camp_id,
                    "donation_date": donation_date_str,
                    "component": component,
                    "volume_ml": volume_ml,
                    "hemoglobin_g_dl": hemoglobin,
                    "bp_systolic": bp_sys,
                    "bp_diastolic": bp_dia,
                    "recorded_by": actor.id,
                    "notes": (payload.get("notes") or "").strip() or None,
                },
            )
            expiry_date = compute_expiry_date(donation_date_str, component)
            unit = repo.create_blood_unit(
                conn,
                {
                    "donation_id": donation["id"],
                    "donor_id": donor_id,
                    "blood_group": donor["blood_group"],
                    "component": component,
                    "volume_ml": volume_ml,
                    "collected_date": donation_date_str,
                    "expiry_date": expiry_date,
                    "screening_status": screening_status,
                    "status": "Available",
                    "storage_location": storage_location,
                },
            )

            existing_last = donor.get("last_donation_date")
            newest_last = (
                donation_date_str
                if not existing_last or donation_date_str >= existing_last
                else existing_last
            )
            repo.update_donor(
                conn,
                donor_id,
                {
                    "last_donation_date": newest_last,
                    "hemoglobin_g_dl": hemoglobin,
                    "total_donations": int(donor["total_donations"]) + 1,
                },
            )
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="RECORD_DONATION",
                entity_type="donation",
                entity_id=donation["id"],
                summary=(
                    f"Recorded {donation['donation_code']} for {donor['donor_code']} "
                    f"-> created {unit['unit_code']} ({unit['blood_group']} {component})"
                ),
            )
            return {"donation": donation, "unit": unit}

    def list_blood_units(
        self,
        *,
        blood_group: str | None = None,
        component: str | None = None,
        status: str | None = None,
        screening_status: str | None = None,
        expiring_days: int | None = None,
    ) -> list[dict[str, Any]]:
        if blood_group and blood_group not in BLOOD_GROUPS:
            raise ValidationError(f"Invalid blood group: {blood_group}")
        if component and component not in BLOOD_COMPONENTS:
            raise ValidationError(f"Invalid component: {component}")
        if status and status not in UNIT_STATUSES:
            raise ValidationError(f"Invalid unit status: {status}")
        if screening_status and screening_status not in SCREENING_STATUSES:
            raise ValidationError(f"Invalid screening status: {screening_status}")
        expiring_before = None
        if expiring_days is not None:
            expiring_before = (date.today() + timedelta(days=expiring_days)).isoformat()
        with self.db.connection() as conn:
            return repo.list_blood_units(
                conn,
                blood_group=blood_group,
                component=component,
                status=status,
                screening_status=screening_status,
                expiring_before=expiring_before,
            )

    def update_blood_unit(
        self, unit_id: int, payload: dict[str, Any], actor: SessionUser
    ) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator", "technician"))
        with self.db.transaction() as conn:
            unit = repo.get_blood_unit_by_id(conn, unit_id)
            if not unit:
                raise NotFoundError(f"Blood unit #{unit_id} not found.")

            if unit["status"] == "Issued":
                raise ConflictError("Issued blood units cannot be modified.")

            updates: dict[str, Any] = {}
            if "screening_status" in payload:
                _require_roles(actor, ("admin", "technician"))
                scr = _require_non_empty_str(payload, "screening_status", "Screening status")
                if scr not in SCREENING_STATUSES:
                    raise ValidationError(
                        f"Screening status must be one of: {', '.join(SCREENING_STATUSES)}."
                    )
                if unit["screening_status"] == "Reactive" and scr != "Reactive":
                    raise ConflictError(
                        "Reactive blood units are permanently quarantined and cannot be cleared."
                    )
                updates["screening_status"] = scr
                if scr == "Reactive":
                    updates["status"] = "Discarded"

            if "status" in payload and "status" not in updates:
                new_status = _require_non_empty_str(payload, "status", "Unit status")
                if new_status not in UNIT_STATUSES:
                    raise ValidationError(f"Status must be one of: {', '.join(UNIT_STATUSES)}.")
                if new_status == "Issued":
                    raise ValidationError(
                        "Units must be issued through a blood request fulfillment workflow."
                    )
                effective_screening = updates.get("screening_status", unit["screening_status"])
                if new_status in ("Available", "Reserved") and effective_screening == "Reactive":
                    raise ConflictError("Reactive units cannot be marked Available or Reserved.")
                if new_status in ("Available", "Reserved") and unit["expiry_date"] < date.today().isoformat():
                    raise ConflictError("Expired units cannot be returned to Available or Reserved.")
                updates["status"] = new_status

            if "storage_location" in payload:
                updates["storage_location"] = _require_non_empty_str(
                    payload, "storage_location", "Storage location"
                )

            updated = repo.update_blood_unit(conn, unit_id, updates)
            assert updated is not None
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="UPDATE_UNIT",
                entity_type="blood_unit",
                entity_id=unit_id,
                summary=(
                    f"Updated {updated['unit_code']}: screening={updated['screening_status']}, "
                    f"status={updated['status']}"
                ),
            )
            return updated

    def run_expiry_scan(
        self, actor: SessionUser | None = None, as_of: date | None = None
    ) -> dict[str, Any]:
        if actor is not None:
            _require_roles(actor, ("admin", "coordinator", "technician"))
        ref_iso = (as_of or date.today()).isoformat()
        with self.db.transaction() as conn:
            expired = repo.mark_expired_units(conn, ref_iso)
            if actor is not None:
                repo.add_audit_log(
                    conn,
                    actor_user_id=actor.id,
                    actor_username=actor.username,
                    action="EXPIRY_SCAN",
                    entity_type="blood_unit",
                    entity_id=None,
                    summary=f"Expiry scan as of {ref_iso} marked {len(expired)} unit(s) Expired",
                )
            return {"as_of": ref_iso, "expired_count": len(expired), "expired_units": expired}

    # --- Blood Requests & Compatibility Matching ---

    def list_blood_requests(
        self,
        *,
        status: str | None = None,
        urgency: str | None = None,
        blood_group: str | None = None,
    ) -> list[dict[str, Any]]:
        if blood_group and blood_group not in BLOOD_GROUPS:
            raise ValidationError(f"Invalid blood group: {blood_group}")
        with self.db.connection() as conn:
            return repo.list_blood_requests(
                conn, status=status, urgency=urgency, blood_group=blood_group
            )

    def create_blood_request(self, payload: dict[str, Any], actor: SessionUser) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator"))
        patient_name = _require_non_empty_str(payload, "patient_name", "Patient name")
        hospital_name = _require_non_empty_str(payload, "hospital_name", "Hospital name")
        blood_group = _require_non_empty_str(payload, "blood_group", "Blood group")
        if blood_group not in BLOOD_GROUPS:
            raise ValidationError(f"Blood group must be one of: {', '.join(BLOOD_GROUPS)}.")
        component = _require_non_empty_str(payload, "component", "Blood component")
        if component not in BLOOD_COMPONENTS:
            raise ValidationError(f"Component must be one of: {', '.join(BLOOD_COMPONENTS)}.")
        units_requested = _parse_int(
            payload.get("units_requested"), "Units requested", min_val=1, max_val=50
        )
        urgency = payload.get("urgency") or "Routine"
        if urgency not in REQUEST_URGENCIES:
            raise ValidationError(
                f"Urgency must be one of: {', '.join(REQUEST_URGENCIES)}."
            )
        required_by_date = _parse_required_date(payload, "required_by_date", "Required by date")

        with self.db.transaction() as conn:
            created = repo.create_blood_request(
                conn,
                {
                    "patient_name": patient_name,
                    "hospital_name": hospital_name,
                    "ward_or_department": (payload.get("ward_or_department") or "").strip() or None,
                    "blood_group": blood_group,
                    "component": component,
                    "units_requested": units_requested,
                    "urgency": urgency,
                    "required_by_date": required_by_date,
                    "requested_by_contact": (payload.get("requested_by_contact") or "").strip() or None,
                    "notes": (payload.get("notes") or "").strip() or None,
                    "created_by": actor.id,
                },
            )
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="CREATE_REQUEST",
                entity_type="blood_request",
                entity_id=created["id"],
                summary=(
                    f"Created {created['request_code']} for {created['hospital_name']}: "
                    f"{created['units_requested']}x {created['blood_group']} {created['component']} ({created['urgency']})"
                ),
            )
            return created

    def find_compatible_units(
        self, request_id: int, as_of: date | None = None
    ) -> dict[str, Any]:
        ref_iso = (as_of or date.today()).isoformat()
        with self.db.connection() as conn:
            req = repo.get_blood_request_by_id(conn, request_id)
            if not req:
                raise NotFoundError(f"Blood request #{request_id} not found.")
            compatible_groups = get_compatible_donor_groups(req["blood_group"], req["component"])
            placeholders = ",".join("?" for _ in compatible_groups)
            rows = conn.execute(
                f"""
                SELECT u.*, d.full_name AS donor_name, d.donor_code
                FROM blood_units u
                JOIN donors d ON d.id = u.donor_id
                WHERE u.component = ?
                  AND u.screening_status = 'Cleared'
                  AND u.status = 'Available'
                  AND u.expiry_date >= ?
                  AND u.blood_group IN ({placeholders})
                """,
                [req["component"], ref_iso, *compatible_groups],
            ).fetchall()

        rank_map = {grp: idx for idx, grp in enumerate(compatible_groups)}
        units = [dict(r) for r in rows]
        for u in units:
            u["match_type"] = "Exact Match" if u["blood_group"] == req["blood_group"] else "Compatible Substitute"
            u["compatibility_rank"] = rank_map[u["blood_group"]]
        # Exact match first, then FEFO (soonest expiry first)
        units.sort(key=lambda u: (u["compatibility_rank"], u["expiry_date"], u["id"]))

        return {
            "request": req,
            "compatible_groups": list(compatible_groups),
            "remaining_units": max(0, int(req["units_requested"]) - int(req["units_fulfilled"])),
            "units": units,
        }

    def fulfill_blood_request(
        self,
        request_id: int,
        payload: dict[str, Any],
        actor: SessionUser,
        as_of: date | None = None,
    ) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator"))
        ref_iso = (as_of or date.today()).isoformat()
        raw_unit_ids = payload.get("unit_ids")
        auto_count = payload.get("auto_count")

        with self.db.transaction() as conn:
            req = repo.get_blood_request_by_id(conn, request_id)
            if not req:
                raise NotFoundError(f"Blood request #{request_id} not found.")
            if req["status"] in ("Fulfilled", "Cancelled"):
                raise ConflictError(f"Request {req['request_code']} is already {req['status']}.")

            remaining = int(req["units_requested"]) - int(req["units_fulfilled"])
            if remaining <= 0:
                raise ConflictError("Request has no remaining units to fulfill.")

            compatible_groups = get_compatible_donor_groups(req["blood_group"], req["component"])
            rank_map = {grp: idx for idx, grp in enumerate(compatible_groups)}

            if raw_unit_ids is not None:
                if not isinstance(raw_unit_ids, list) or not raw_unit_ids:
                    raise ValidationError("Provide at least one unit ID to issue.")
                selected_ids: list[int] = []
                for uid in raw_unit_ids:
                    parsed_uid = _parse_int(uid, "Unit ID", min_val=1, max_val=10_000_000)
                    if parsed_uid not in selected_ids:
                        selected_ids.append(parsed_uid)
            elif auto_count is not None:
                wanted = _parse_int(auto_count, "Auto-allocate unit count", min_val=1, max_val=remaining)
                placeholders = ",".join("?" for _ in compatible_groups)
                rows = conn.execute(
                    f"""
                    SELECT * FROM blood_units
                    WHERE component = ?
                      AND screening_status = 'Cleared'
                      AND status = 'Available'
                      AND expiry_date >= ?
                      AND blood_group IN ({placeholders})
                    """,
                    [req["component"], ref_iso, *compatible_groups],
                ).fetchall()
                candidates = sorted(
                    [dict(r) for r in rows],
                    key=lambda u: (rank_map[u["blood_group"]], u["expiry_date"], u["id"]),
                )
                if len(candidates) < wanted:
                    raise ConflictError(
                        f"Only {len(candidates)} compatible cleared unit(s) available; requested {wanted}."
                    )
                selected_ids = [int(c["id"]) for c in candidates[:wanted]]
            else:
                raise ValidationError("Specify either 'unit_ids' or 'auto_count'.")

            if len(selected_ids) > remaining:
                raise ValidationError(
                    f"Cannot issue {len(selected_ids)} unit(s); request only needs {remaining} more."
                )

            issued_units: list[dict[str, Any]] = []
            issued_ts = utc_now_iso()
            for uid in selected_ids:
                unit = repo.get_blood_unit_by_id(conn, uid)
                if not unit:
                    raise NotFoundError(f"Blood unit #{uid} not found.")
                if unit["status"] != "Available":
                    raise ConflictError(
                        f"Unit {unit['unit_code']} is '{unit['status']}' and cannot be issued."
                    )
                if unit["screening_status"] != "Cleared":
                    raise ConflictError(
                        f"Unit {unit['unit_code']} screening is '{unit['screening_status']}' (must be Cleared)."
                    )
                if unit["expiry_date"] < ref_iso:
                    raise ConflictError(
                        f"Unit {unit['unit_code']} expired on {unit['expiry_date']}."
                    )
                if unit["component"] != req["component"]:
                    raise ConflictError(
                        f"Unit {unit['unit_code']} is {unit['component']}, request requires {req['component']}."
                    )
                if not is_unit_compatible(unit["blood_group"], req["blood_group"], req["component"]):
                    raise ConflictError(
                        f"Unit {unit['unit_code']} ({unit['blood_group']}) is incompatible with {req['blood_group']} {req['component']}."
                    )
                updated_unit = repo.update_blood_unit(
                    conn,
                    uid,
                    {
                        "status": "Issued",
                        "issued_to_request_id": request_id,
                        "issued_at": issued_ts,
                    },
                )
                assert updated_unit is not None
                issued_units.append(updated_unit)

            new_fulfilled = int(req["units_fulfilled"]) + len(issued_units)
            new_status = "Fulfilled" if new_fulfilled >= int(req["units_requested"]) else "Partially Fulfilled"
            updated_req = repo.update_blood_request(
                conn,
                request_id,
                {"units_fulfilled": new_fulfilled, "status": new_status},
            )
            assert updated_req is not None
            codes = ", ".join(u["unit_code"] for u in issued_units)
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="ISSUE_BLOOD_UNITS",
                entity_type="blood_request",
                entity_id=request_id,
                summary=f"Issued {len(issued_units)} unit(s) [{codes}] to {updated_req['request_code']} ({updated_req['status']})",
            )
            return {"request": updated_req, "issued_units": issued_units}

    def update_blood_request(
        self, request_id: int, payload: dict[str, Any], actor: SessionUser
    ) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator"))
        with self.db.transaction() as conn:
            req = repo.get_blood_request_by_id(conn, request_id)
            if not req:
                raise NotFoundError(f"Blood request #{request_id} not found.")
            updates: dict[str, Any] = {}
            if "status" in payload:
                new_status = _require_non_empty_str(payload, "status", "Status")
                if new_status != "Cancelled":
                    raise ValidationError("Request status may only be updated to 'Cancelled' manually.")
                if req["status"] == "Fulfilled":
                    raise ConflictError("Fulfilled requests cannot be cancelled.")
                updates["status"] = "Cancelled"
            if "urgency" in payload:
                urg = _require_non_empty_str(payload, "urgency", "Urgency")
                if urg not in REQUEST_URGENCIES:
                    raise ValidationError(f"Urgency must be one of: {', '.join(REQUEST_URGENCIES)}.")
                updates["urgency"] = urg
            if "notes" in payload:
                updates["notes"] = (payload.get("notes") or "").strip() or None

            updated = repo.update_blood_request(conn, request_id, updates)
            assert updated is not None
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="UPDATE_REQUEST",
                entity_type="blood_request",
                entity_id=request_id,
                summary=f"Updated {updated['request_code']} -> status={updated['status']}, urgency={updated['urgency']}",
            )
            return updated

    # --- Donation Camps ---

    def list_camps(self) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            return repo.list_camps(conn)

    def create_camp(self, payload: dict[str, Any], actor: SessionUser) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator"))
        name = _require_non_empty_str(payload, "name", "Camp name")
        location = _require_non_empty_str(payload, "location", "Location")
        city = _require_non_empty_str(payload, "city", "City")
        organizer = _require_non_empty_str(payload, "organizer", "Organizer")
        camp_date = _parse_required_date(payload, "camp_date", "Camp date")
        target_units = _parse_int(
            payload.get("target_units", 50), "Target units", min_val=5, max_val=2000
        )
        status = payload.get("status") or "Planned"
        if status not in CAMP_STATUSES:
            raise ValidationError(f"Status must be one of: {', '.join(CAMP_STATUSES)}.")

        with self.db.transaction() as conn:
            camp = repo.create_camp(
                conn,
                {
                    "name": name,
                    "location": location,
                    "city": city,
                    "organizer": organizer,
                    "camp_date": camp_date,
                    "target_units": target_units,
                    "status": status,
                    "notes": (payload.get("notes") or "").strip() or None,
                },
            )
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="CREATE_CAMP",
                entity_type="camp",
                entity_id=camp["id"],
                summary=f"Scheduled camp {camp['camp_code']}: {camp['name']} ({camp['camp_date']})",
            )
            return camp

    def update_camp(
        self, camp_id: int, payload: dict[str, Any], actor: SessionUser
    ) -> dict[str, Any]:
        _require_roles(actor, ("admin", "coordinator"))
        updates: dict[str, Any] = {}
        if "status" in payload:
            st = _require_non_empty_str(payload, "status", "Status")
            if st not in CAMP_STATUSES:
                raise ValidationError(f"Status must be one of: {', '.join(CAMP_STATUSES)}.")
            updates["status"] = st
        if "target_units" in payload:
            updates["target_units"] = _parse_int(
                payload.get("target_units"), "Target units", min_val=5, max_val=2000
            )
        if "notes" in payload:
            updates["notes"] = (payload.get("notes") or "").strip() or None

        with self.db.transaction() as conn:
            existing = repo.get_camp_by_id(conn, camp_id)
            if not existing:
                raise NotFoundError(f"Camp #{camp_id} not found.")
            updated = repo.update_camp(conn, camp_id, updates)
            assert updated is not None
            repo.add_audit_log(
                conn,
                actor_user_id=actor.id,
                actor_username=actor.username,
                action="UPDATE_CAMP",
                entity_type="camp",
                entity_id=camp_id,
                summary=f"Updated camp {updated['camp_code']} -> {updated['status']}",
            )
            return updated

    # --- Dashboard, Audit & Export ---

    def get_dashboard_summary(self, as_of: date | None = None) -> dict[str, Any]:
        ref = as_of or date.today()
        ref_iso = ref.isoformat()
        soon_iso = (ref + timedelta(days=7)).isoformat()

        with self.db.connection() as conn:
            donors = repo.list_donors(conn, include_inactive=False)
            units = repo.list_blood_units(conn)
            requests = repo.list_blood_requests(conn)
            camps = repo.list_camps(conn)
            audits = repo.list_audit_logs(conn, limit=12)

        eligible_count = 0
        for donor in donors:
            res = assess_donor_eligibility(
                date_of_birth=donor["date_of_birth"],
                weight_kg=float(donor["weight_kg"]),
                hemoglobin_g_dl=donor.get("hemoglobin_g_dl"),
                last_donation_date=donor.get("last_donation_date"),
                medical_deferral_until=donor.get("medical_deferral_until"),
                deferral_reason=donor.get("deferral_reason"),
                is_active=True,
                as_of=ref,
            )
            if res.eligible:
                eligible_count += 1

        group_stats: dict[str, dict[str, Any]] = {
            bg: {
                "blood_group": bg,
                "available_cleared": 0,
                "pending_screening": 0,
                "expiring_soon": 0,
                "stock_health": "Critical",
            }
            for bg in BLOOD_GROUPS
        }

        total_cleared_available = 0
        total_pending_screening = 0
        total_reactive = 0
        expiring_soon_units: list[dict[str, Any]] = []

        for unit in units:
            bg = unit["blood_group"]
            if unit["screening_status"] == "Reactive":
                total_reactive += 1
            if (
                unit["status"] == "Available"
                and unit["screening_status"] == "Cleared"
                and unit["expiry_date"] >= ref_iso
            ):
                total_cleared_available += 1
                group_stats[bg]["available_cleared"] += 1
                if unit["expiry_date"] <= soon_iso:
                    group_stats[bg]["expiring_soon"] += 1
                    expiring_soon_units.append(unit)
            elif (
                unit["status"] in ("Available", "Reserved")
                and unit["screening_status"] == "Pending"
                and unit["expiry_date"] >= ref_iso
            ):
                total_pending_screening += 1
                group_stats[bg]["pending_screening"] += 1

        for bg in BLOOD_GROUPS:
            group_stats[bg]["stock_health"] = stock_health_level(
                group_stats[bg]["available_cleared"]
            )

        open_requests = [
            r for r in requests if r["status"] in ("Pending", "Partially Fulfilled")
        ]
        emergency_requests = [r for r in open_requests if r["urgency"] == "Emergency"]
        active_camps = [c for c in camps if c["status"] in ("Planned", "Active")]

        return {
            "as_of": ref_iso,
            "kpis": {
                "total_donors": len(donors),
                "eligible_donors": eligible_count,
                "deferred_donors": len(donors) - eligible_count,
                "available_cleared_units": total_cleared_available,
                "pending_screening_units": total_pending_screening,
                "expiring_soon_units": len(expiring_soon_units),
                "reactive_units": total_reactive,
                "open_requests": len(open_requests),
                "emergency_requests": len(emergency_requests),
                "active_camps": len(active_camps),
            },
            "inventory_by_group": [group_stats[bg] for bg in BLOOD_GROUPS],
            "expiring_soon_list": expiring_soon_units[:8],
            "open_requests_list": open_requests[:8],
            "recent_audits": audits,
        }

    def list_audit_logs(self, limit: int = 100) -> list[dict[str, Any]]:
        with self.db.connection() as conn:
            return repo.list_audit_logs(conn, limit=limit)

    def export_csv(self, resource: str) -> tuple[str, str]:
        buf = io.StringIO()
        writer = csv.writer(buf)

        if resource == "donors":
            rows = self.list_donors(include_inactive=True)
            writer.writerow([
                "donor_code", "full_name", "blood_group", "date_of_birth", "gender",
                "phone", "email", "city", "weight_kg", "hemoglobin_g_dl",
                "last_donation_date", "total_donations", "eligibility_status", "next_eligible_date",
            ])
            for d in rows:
                writer.writerow([
                    _csv_safe(d["donor_code"]),
                    _csv_safe(d["full_name"]),
                    _csv_safe(d["blood_group"]),
                    d["date_of_birth"],
                    d["gender"],
                    _csv_safe(d["phone"]),
                    _csv_safe(d.get("email") or ""),
                    _csv_safe(d["city"]),
                    d["weight_kg"],
                    d.get("hemoglobin_g_dl") or "",
                    d.get("last_donation_date") or "",
                    d["total_donations"],
                    d["eligibility"]["status"],
                    d["eligibility"]["next_eligible_date"] or "",
                ])
            return "donors.csv", buf.getvalue()

        if resource == "units":
            rows = self.list_blood_units()
            writer.writerow([
                "unit_code", "blood_group", "component", "volume_ml",
                "collected_date", "expiry_date", "screening_status", "status",
                "storage_location", "donor_code", "issued_request_code",
            ])
            for u in rows:
                writer.writerow([
                    _csv_safe(u["unit_code"]),
                    u["blood_group"],
                    u["component"],
                    u["volume_ml"],
                    u["collected_date"],
                    u["expiry_date"],
                    u["screening_status"],
                    u["status"],
                    _csv_safe(u["storage_location"]),
                    _csv_safe(u["donor_code"]),
                    _csv_safe(u.get("issued_request_code") or ""),
                ])
            return "blood_inventory.csv", buf.getvalue()

        if resource == "requests":
            rows = self.list_blood_requests()
            writer.writerow([
                "request_code", "patient_name", "hospital_name", "blood_group",
                "component", "units_requested", "units_fulfilled", "urgency",
                "required_by_date", "status",
            ])
            for r in rows:
                writer.writerow([
                    _csv_safe(r["request_code"]),
                    _csv_safe(r["patient_name"]),
                    _csv_safe(r["hospital_name"]),
                    r["blood_group"],
                    r["component"],
                    r["units_requested"],
                    r["units_fulfilled"],
                    r["urgency"],
                    r["required_by_date"],
                    r["status"],
                ])
            return "blood_requests.csv", buf.getvalue()

        if resource == "donations":
            rows = self.list_donations()
            writer.writerow([
                "donation_code", "donor_code", "donor_name", "blood_group",
                "component", "volume_ml", "hemoglobin_g_dl", "donation_date",
                "unit_code", "camp_name",
            ])
            for d in rows:
                writer.writerow([
                    _csv_safe(d["donation_code"]),
                    _csv_safe(d["donor_code"]),
                    _csv_safe(d["donor_name"]),
                    d["blood_group"],
                    d["component"],
                    d["volume_ml"],
                    d["hemoglobin_g_dl"],
                    d["donation_date"],
                    _csv_safe(d.get("unit_code") or ""),
                    _csv_safe(d.get("camp_name") or ""),
                ])
            return "donations.csv", buf.getvalue()

        raise NotFoundError(f"Unknown CSV export resource: {resource}")
