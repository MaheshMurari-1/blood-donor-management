"""Clinical domain rules: blood groups, compatibility, shelf-life, and donor eligibility."""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import date, datetime, timedelta

BLOOD_GROUPS: tuple[str, ...] = ("A+", "A-", "B+", "B-", "AB+", "AB-", "O+", "O-")
GENDERS: tuple[str, ...] = ("Female", "Male", "Other")
BLOOD_COMPONENTS: tuple[str, ...] = (
    "Whole Blood",
    "Packed RBC",
    "Platelets",
    "Fresh Frozen Plasma",
)
SCREENING_STATUSES: tuple[str, ...] = ("Pending", "Cleared", "Reactive")
UNIT_STATUSES: tuple[str, ...] = ("Available", "Reserved", "Issued", "Expired", "Discarded")
REQUEST_URGENCIES: tuple[str, ...] = ("Routine", "Urgent", "Emergency")
REQUEST_STATUSES: tuple[str, ...] = ("Pending", "Partially Fulfilled", "Fulfilled", "Cancelled")
CAMP_STATUSES: tuple[str, ...] = ("Planned", "Active", "Completed", "Cancelled")
USER_ROLES: tuple[str, ...] = ("admin", "coordinator", "technician")

COMPONENT_SHELF_LIFE_DAYS: dict[str, int] = {
    "Whole Blood": 35,
    "Packed RBC": 42,
    "Platelets": 5,
    "Fresh Frozen Plasma": 365,
}

DEFAULT_VOLUME_ML: dict[str, int] = {
    "Whole Blood": 450,
    "Packed RBC": 300,
    "Platelets": 250,
    "Fresh Frozen Plasma": 220,
}

# RBC & Whole Blood compatibility: recipient blood group -> ordered donor groups (exact match first)
RBC_COMPATIBILITY: dict[str, tuple[str, ...]] = {
    "O-": ("O-",),
    "O+": ("O+", "O-"),
    "A-": ("A-", "O-"),
    "A+": ("A+", "A-", "O+", "O-"),
    "B-": ("B-", "O-"),
    "B+": ("B+", "B-", "O+", "O-"),
    "AB-": ("AB-", "A-", "B-", "O-"),
    "AB+": ("AB+", "AB-", "A+", "A-", "B+", "B-", "O+", "O-"),
}

# Fresh Frozen Plasma ABO compatibility (reverse of RBCs; Rh-negative/positive preferred exact first)
PLASMA_ABO_COMPATIBILITY: dict[str, tuple[str, ...]] = {
    "O": ("O", "A", "B", "AB"),
    "A": ("A", "AB"),
    "B": ("B", "AB"),
    "AB": ("AB",),
}

MIN_DONOR_AGE = 18
MAX_DONOR_AGE = 65
MIN_WEIGHT_KG = 50.0
MIN_HEMOGLOBIN_G_DL = 12.5
MIN_DONATION_INTERVAL_DAYS = 56
LOW_STOCK_THRESHOLD = 3
CRITICAL_STOCK_THRESHOLD = 1


@dataclass(frozen=True)
class EligibilityResult:
    """Computed medical eligibility assessment for a blood donor."""

    eligible: bool
    status: str
    reasons: list[str]
    next_eligible_date: str | None
    days_remaining: int
    age_years: int

    def to_dict(self) -> dict:
        return asdict(self)


def parse_iso_date(value: str | date) -> date:
    """Parse a YYYY-MM-DD string or date object into a date."""
    if isinstance(value, date) and not isinstance(value, datetime):
        return value
    return date.fromisoformat(str(value).strip()[:10])


def calculate_age_years(dob: str | date, as_of: date | None = None) -> int:
    """Calculate completed years of age on as_of date."""
    birth = parse_iso_date(dob)
    ref = as_of or date.today()
    years = ref.year - birth.year - ((ref.month, ref.day) < (birth.month, birth.day))
    return years


def compute_expiry_date(collected_date: str | date, component: str) -> str:
    """Compute blood unit expiry ISO date from collection date and component shelf life."""
    if component not in COMPONENT_SHELF_LIFE_DAYS:
        raise ValueError(f"Unsupported blood component: {component}")
    collected = parse_iso_date(collected_date)
    expiry = collected + timedelta(days=COMPONENT_SHELF_LIFE_DAYS[component])
    return expiry.isoformat()


def _abo_part(blood_group: str) -> str:
    return blood_group[:-1]


def _rh_part(blood_group: str) -> str:
    return blood_group[-1]


def get_compatible_donor_groups(recipient_blood_group: str, component: str) -> tuple[str, ...]:
    """Return compatible donor blood groups ordered by clinical preference (exact match first)."""
    if recipient_blood_group not in BLOOD_GROUPS:
        raise ValueError(f"Invalid blood group: {recipient_blood_group}")
    if component not in BLOOD_COMPONENTS:
        raise ValueError(f"Invalid blood component: {component}")

    if component in ("Whole Blood", "Packed RBC"):
        return RBC_COMPATIBILITY[recipient_blood_group]

    if component == "Fresh Frozen Plasma":
        rec_abo = _abo_part(recipient_blood_group)
        rec_rh = _rh_part(recipient_blood_group)
        compatible_abos = PLASMA_ABO_COMPATIBILITY[rec_abo]
        ordered: list[str] = []
        # Exact match first, then same ABO alternate Rh, then other compatible ABOs
        for abo in compatible_abos:
            same_rh = f"{abo}{rec_rh}"
            alt_rh = f"{abo}{'-' if rec_rh == '+' else '+'}"
            ordered.append(same_rh)
            ordered.append(alt_rh)
        return tuple(ordered)

    # Platelets: prefer ABO/Rh identical, then ABO-compatible RBC-style or Rh-identical fallback
    # Standard platelet practice prefers ABO-identical first; here we prioritize exact, then same ABO, then O-/O+
    exact = recipient_blood_group
    rec_abo = _abo_part(recipient_blood_group)
    alt_rh = f"{rec_abo}{'-' if _rh_part(recipient_blood_group) == '+' else '+'}"
    candidates = [exact, alt_rh]
    for fallback in RBC_COMPATIBILITY[recipient_blood_group]:
        if fallback not in candidates:
            candidates.append(fallback)
    return tuple(candidates)


def is_unit_compatible(donor_group: str, recipient_group: str, component: str) -> bool:
    """Check whether a blood unit of donor_group can be transfused for recipient_group & component."""
    return donor_group in get_compatible_donor_groups(recipient_group, component)


def assess_donor_eligibility(
    *,
    date_of_birth: str | date,
    weight_kg: float,
    hemoglobin_g_dl: float | None = None,
    last_donation_date: str | date | None = None,
    medical_deferral_until: str | date | None = None,
    deferral_reason: str | None = None,
    is_active: bool = True,
    as_of: date | None = None,
) -> EligibilityResult:
    """Evaluate donor clinical eligibility for whole blood / apheresis donation."""
    ref = as_of or date.today()
    age = calculate_age_years(date_of_birth, ref)
    reasons: list[str] = []
    deferral_dates: list[date] = []

    if not is_active:
        reasons.append("Donor profile is marked inactive.")

    if age < MIN_DONOR_AGE:
        reasons.append(f"Age {age} is below minimum {MIN_DONOR_AGE} years.")
        dob = parse_iso_date(date_of_birth)
        try:
            eligible_birthday = dob.replace(year=dob.year + MIN_DONOR_AGE)
        except ValueError:
            # Handle Feb 29 birthdays cleanly
            eligible_birthday = dob.replace(year=dob.year + MIN_DONOR_AGE, month=3, day=1)
        deferral_dates.append(eligible_birthday)
    elif age > MAX_DONOR_AGE:
        reasons.append(f"Age {age} exceeds maximum donor limit of {MAX_DONOR_AGE} years.")

    if weight_kg < MIN_WEIGHT_KG:
        reasons.append(f"Weight {weight_kg:.1f} kg is below minimum {MIN_WEIGHT_KG:.0f} kg.")

    if hemoglobin_g_dl is not None and hemoglobin_g_dl < MIN_HEMOGLOBIN_G_DL:
        reasons.append(
            f"Hemoglobin {hemoglobin_g_dl:.1f} g/dL is below minimum {MIN_HEMOGLOBIN_G_DL:.1f} g/dL."
        )

    if last_donation_date:
        last_date = parse_iso_date(last_donation_date)
        if last_date > ref:
            reasons.append("Last donation date cannot be in the future.")
        else:
            next_interval_date = last_date + timedelta(days=MIN_DONATION_INTERVAL_DAYS)
            if ref < next_interval_date:
                days_since = (ref - last_date).days
                reasons.append(
                    f"Only {days_since} days since last donation (minimum {MIN_DONATION_INTERVAL_DAYS} days)."
                )
                deferral_dates.append(next_interval_date)

    if medical_deferral_until:
        med_date = parse_iso_date(medical_deferral_until)
        if ref < med_date:
            reason_suffix = f": {deferral_reason.strip()}" if deferral_reason and deferral_reason.strip() else ""
            reasons.append(f"Medical deferral active until {med_date.isoformat()}{reason_suffix}.")
            deferral_dates.append(med_date)

    if not is_active:
        status = "Inactive"
        eligible = False
    elif reasons:
        status = "Deferred"
        eligible = False
    else:
        status = "Eligible"
        eligible = True

    next_date = max(deferral_dates) if deferral_dates else None
    days_remaining = (next_date - ref).days if next_date and next_date > ref else 0

    return EligibilityResult(
        eligible=eligible,
        status=status,
        reasons=reasons,
        next_eligible_date=next_date.isoformat() if next_date else None,
        days_remaining=days_remaining,
        age_years=age,
    )


def stock_health_level(available_units: int) -> str:
    """Classify inventory stock health for a blood group."""
    if available_units <= CRITICAL_STOCK_THRESHOLD:
        return "Critical"
    if available_units <= LOW_STOCK_THRESHOLD:
        return "Low"
    return "Healthy"
