"""Normalise supported fields without guessing missing values."""

import re
from datetime import date

FIELDS = (
    "record_id", "property_id", "property_address", "certificate_type",
    "certificate_reference", "issue_date", "expiry_date", "review_status",
)
DATE_FIELDS = ("issue_date", "expiry_date")
DATE_FORMATS = (
    (r"([0-9]{4})-([0-9]{2})-([0-9]{2})", (0, 1, 2)),
    (r"([0-9]{2})/([0-9]{2})/([0-9]{4})", (2, 1, 0)),
    (r"([0-9]{2})-([0-9]{2})-([0-9]{4})", (2, 1, 0)),
    (r"([0-9]{4})/([0-9]{2})/([0-9]{2})", (0, 1, 2)),
)
CERTIFICATE_TYPES = ("GAS_SAFETY", "EICR", "EPC", "FIRE_RISK_ASSESSMENT", "OTHER")
REVIEW_STATUSES = ("PENDING", "REVIEWED", "ACTION_REQUIRED")
CERTIFICATE_ALIASES = {
    "GAS SAFETY": "GAS_SAFETY",
    "GAS SAFETY CERTIFICATE": "GAS_SAFETY",
    "ELECTRICAL INSTALLATION CONDITION REPORT": "EICR",
    "ENERGY PERFORMANCE CERTIFICATE": "EPC",
    "FIRE RISK ASSESSMENT": "FIRE_RISK_ASSESSMENT",
}


def normalise_date(value: str) -> str:
    """Return an ISO calendar date or raise ValueError."""
    for pattern, order in DATE_FORMATS:
        match = re.fullmatch(pattern, value.strip())
        if match:
            parts = match.groups()
            return date(*(int(parts[index]) for index in order)).isoformat()
    raise ValueError("Unsupported date format")


def normalise_record(raw: dict[str, str]) -> tuple[dict[str, str], list[str]]:
    """Return normalised fields and the names of unparseable date fields."""
    record = {field: raw[field].strip() for field in FIELDS}
    record["property_address"] = " ".join(record["property_address"].split())
    category = " ".join(record["certificate_type"].upper().split())
    record["certificate_type"] = CERTIFICATE_ALIASES.get(category, category)
    status = " ".join(record["review_status"].upper().split())
    record["review_status"] = "ACTION_REQUIRED" if status == "ACTION REQUIRED" else status
    invalid_dates = []
    for field in DATE_FIELDS:
        if record[field]:
            try:
                record[field] = normalise_date(record[field])
            except ValueError:
                invalid_dates.append(field)
    return record, invalid_dates
