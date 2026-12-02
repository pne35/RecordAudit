"""Read and validate property certificate records in source order."""

import csv
from collections import Counter, defaultdict
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from .normalise import DATE_FIELDS, FIELDS, normalise_record

EXCEPTION_DETAILS = {
    "MISSING_FIELD": ("Required value is missing.", "Check the source document and confirm the missing value."),
    "INVALID_DATE": ("Date is impossible or uses an unsupported format.", "Check the original certificate document and correct the date."),
    "INVALID_DATE_RANGE": ("Recorded expiry precedes the issue date.", "Check both dates against the original document."),
    "INVALID_CERTIFICATE_TYPE": ("Certificate category is unrecognised.", "Confirm the document type and select a supported category."),
    "INVALID_REVIEW_STATUS": ("Review status is unrecognised.", "Confirm the recorded review status with the reviewer."),
    "FUTURE_ISSUE_DATE": ("Issue date is after the reference date.", "Check the issue date against the original certificate document."),
    "MALFORMED_ROW": ("Column count differs from the header.", "Correct the CSV row structure."),
    "DUPLICATE_RECORD": ("An earlier row has the same normalised values.", "Review the first occurrence and confirm the duplicate."),
    "CONFLICTING_ID": ("This record ID has distinct normalised records.", "Investigate conflicting record details."),
    "EXPIRED": ("Recorded expiry is before the reference date.", "Confirm the recorded expiry date and arrange a human renewal review."),
    "EXPIRING_SOON": ("Recorded expiry falls within the warning window.", "Arrange a human review of the renewal requirement."),
    "REVIEW_PENDING": ("The input record awaits review.", "Arrange a human review of the certificate record."),
    "REVIEW_ACTION_REQUIRED": ("The input record is marked as requiring action.", "Ask the reviewer to confirm the outstanding action."),
    "POSSIBLE_DUPLICATE_CERTIFICATE": (
        "Different record IDs share this property, category and certificate reference.",
        "Compare the original documents and confirm whether the records refer to the same certificate.",
    ),
}
REVIEW_WARNINGS = {"PENDING": "REVIEW_PENDING", "ACTION_REQUIRED": "REVIEW_ACTION_REQUIRED"}
WARNINGS = {"EXPIRED", "EXPIRING_SOON", "POSSIBLE_DUPLICATE_CERTIFICATE", *REVIEW_WARNINGS.values()}
IDENTITY_FIELDS = FIELDS[:5]
CERTIFICATE_KEY_FIELDS = ("property_id", "certificate_type", "certificate_reference")


@dataclass(frozen=True)
class Finding:
    source_row: int
    record_id: str
    property_id: str
    property_address: str
    certificate_type: str
    certificate_reference: str
    severity: str
    exception_code: str
    field: str
    original_value: str
    description: str
    suggested_action: str
    review_status: str = "PENDING"


@dataclass
class Audit:
    total: int
    blanks: int
    clean: list[dict[str, str]]
    findings: list[Finding]
    property_count: int
    certificate_counts: dict[str, int]


def add_finding(findings, row, record, code, field, original):
    description, action = EXCEPTION_DETAILS[code]
    findings.append(Finding(
        row, *(record.get(field, "") for field in IDENTITY_FIELDS),
        "WARNING" if code in WARNINGS else "ERROR",
        code, field, original, description, action,
    ))


def validate_record(row, raw, record, invalid_dates, as_of, config, findings):
    for field in config["required_fields"]:
        if not record[field]:
            add_finding(findings, row, record, "MISSING_FIELD", field, raw[field])
        elif field in invalid_dates:
            add_finding(findings, row, record, "INVALID_DATE", field, raw[field])

    category = record["certificate_type"]
    if category and category not in config["accepted_certificate_types"]:
        add_finding(findings, row, record, "INVALID_CERTIFICATE_TYPE",
                    "certificate_type", raw["certificate_type"])
    status = record["review_status"]
    if status and status not in config["accepted_review_statuses"]:
        add_finding(findings, row, record, "INVALID_REVIEW_STATUS", "review_status", raw["review_status"])

    issue, expiry = (
        date.fromisoformat(record[field]) if record[field] and field not in invalid_dates else None
        for field in DATE_FIELDS
    )
    if issue is not None and issue > as_of:
        add_finding(findings, row, record, "FUTURE_ISSUE_DATE", "issue_date", raw["issue_date"])
    if expiry is not None:
        original = raw["expiry_date"]
        if issue is not None and expiry < issue:
            add_finding(findings, row, record, "INVALID_DATE_RANGE", "expiry_date", original)
        days_left = (expiry - as_of).days
        warning_days = config.get("certificate_warning_days", {}).get(category, config["expiry_warning_days"])
        if days_left < 0:
            add_finding(findings, row, record, "EXPIRED", "expiry_date", original)
        elif days_left <= warning_days:
            add_finding(findings, row, record, "EXPIRING_SOON", "expiry_date", original)

    if status in config["accepted_review_statuses"] and status in REVIEW_WARNINGS:
        add_finding(findings, row, record, REVIEW_WARNINGS[status], "review_status", raw["review_status"])


def audit_csv(path: Path, as_of: date, config: dict) -> Audit:
    total = blanks = 0
    records = []
    malformed_ids = []
    findings = []
    id_records = defaultdict(set)
    certificate_ids = defaultdict(set)
    properties = set()
    certificate_counts = dict.fromkeys(config["accepted_certificate_types"], 0)
    other_category_counts = Counter()
    seen = set()
    with path.open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source, strict=True)
        try:
            header = [field.strip() for field in next(reader, [])]
            missing = [field for field in config["required_fields"] if field not in header]
            if missing:
                raise ValueError("Missing required headers: " + ", ".join(missing))
            if "" in header:
                raise ValueError("CSV contains an empty header name")
            if len(header) != len(set(header)):
                raise ValueError("CSV contains duplicate headers")
            indices = {field: header.index(field) for field in FIELDS}
            while True:
                row = reader.line_num + 1
                values = next(reader, None)
                if values is None:
                    break
                if (len(values) <= 1 or len(values) == len(header)) and not any(
                    value.strip() for value in values
                ):
                    blanks += 1
                    continue
                total += 1
                if len(values) != len(header):
                    partial = {field: values[indices[field]].strip() for field in IDENTITY_FIELDS
                               if indices[field] < len(values)}
                    if partial.get("record_id"):
                        malformed_ids.append((row, partial, values[indices["record_id"]]))
                    add_finding(findings, row, partial, "MALFORMED_ROW", "", repr(values))
                    continue
                raw = {field: values[index] for field, index in indices.items()}
                record, invalid_dates = normalise_record(raw)
                records.append((row, raw, record))
                if record["property_id"]:
                    properties.add(record["property_id"])
                category = record["certificate_type"]
                if category in certificate_counts:
                    certificate_counts[category] += 1
                else:
                    other_category_counts["unrecognised" if category else "missing"] += 1
                validate_record(row, raw, record, invalid_dates, as_of, config, findings)

                key = tuple(record[field] for field in FIELDS)
                record_id = record["record_id"]
                if key in seen:
                    add_finding(findings, row, record, "DUPLICATE_RECORD", "record_id", raw["record_id"])
                seen.add(key)
                if record_id:
                    id_records[record_id].add(key)
                    certificate_key = tuple(record[field] for field in CERTIFICATE_KEY_FIELDS)
                    if all(certificate_key) and category in certificate_counts:
                        certificate_ids[certificate_key].add(record_id)
        except csv.Error as error:
            raise ValueError(f"CSV parsing failed near line {reader.line_num}: {error}") from error

    conflicting_ids = {record_id for record_id, keys in id_records.items() if len(keys) > 1}
    possible_duplicates = {key for key, ids in certificate_ids.items() if len(ids) > 1}
    for row, raw, record in records:
        if record["record_id"] in conflicting_ids:
            add_finding(findings, row, record, "CONFLICTING_ID", "record_id", raw["record_id"])
        certificate_key = tuple(record[field] for field in CERTIFICATE_KEY_FIELDS)
        if record["record_id"] and certificate_key in possible_duplicates:
            add_finding(findings, row, record, "POSSIBLE_DUPLICATE_CERTIFICATE",
                        "certificate_reference", raw["certificate_reference"])

    for row, partial, original_id in malformed_ids:
        if partial["record_id"] in conflicting_ids:
            add_finding(findings, row, partial, "CONFLICTING_ID", "record_id", original_id)

    excluded = {finding.source_row for finding in findings if finding.severity == "ERROR"}
    clean = [record for row, _, record in records if row not in excluded]
    for label in ("missing", "unrecognised"):
        certificate_counts[label] = other_category_counts[label]
    return Audit(total, blanks, clean, sorted(findings, key=lambda finding: finding.source_row),
                 len(properties), certificate_counts)
