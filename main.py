"""Command-line entry point for RecordAudit."""

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

from src.normalise import CERTIFICATE_TYPES, FIELDS, REVIEW_STATUSES
from src.reporting import write_reports
from src.validate import audit_csv


def parse_as_of(value):
    if re.fullmatch(r"[0-9]{4}-[0-9]{2}-[0-9]{2}", value):
        try:
            return date.fromisoformat(value)
        except ValueError:
            pass
    raise argparse.ArgumentTypeError("use a valid date in YYYY-MM-DD format")


def unique_config_keys(pairs):
    config = {}
    for key, value in pairs:
        if key in config:
            raise ValueError(f"Duplicate configuration key: {key!r}")
        config[key] = value
    return config


def load_config(path):
    with path.open(encoding="utf-8-sig") as stream:
        config = json.load(stream, object_pairs_hook=unique_config_keys)
    required = {"required_fields", "accepted_certificate_types", "accepted_review_statuses",
                "expiry_warning_days"}
    if not isinstance(config, dict) or not required <= config.keys() or (
        config.keys() - required - {"certificate_warning_days", "column_aliases"}
    ):
        raise ValueError("Config has missing or unknown settings")
    for setting, values in (
        ("required_fields", FIELDS),
        ("accepted_certificate_types", CERTIFICATE_TYPES),
        ("accepted_review_statuses", REVIEW_STATUSES),
    ):
        configured = config[setting]
        if (not isinstance(configured, list) or len(configured) != len(values)
                or any(value not in configured for value in values)):
            raise ValueError(f"{setting} must list each of the supported values exactly once")

    days = config["expiry_warning_days"]
    if type(days) is not int or days < 0:
        raise ValueError("expiry_warning_days must be a non-negative integer")
    overrides = config.get("certificate_warning_days", {})
    if not isinstance(overrides, dict):
        raise ValueError("certificate_warning_days must map certificate types to day counts")
    for category, days in overrides.items():
        if category not in config["accepted_certificate_types"]:
            raise ValueError(f"Unknown certificate type in certificate_warning_days: {category}")
        if type(days) is not int or days < 0:
            raise ValueError(f"Warning days for {category} must be a non-negative integer")
    return config


def main(argv=None):
    parser = argparse.ArgumentParser(description="Audit synthetic residential property certificate records.")
    parser.add_argument("--input", required=True, type=Path, help="source CSV")
    parser.add_argument("--output", default=Path("output"), type=Path, help="report directory")
    parser.add_argument("--as-of", type=parse_as_of, help="reference date (default: local today)")
    parser.add_argument("--config", default=Path(__file__).resolve().with_name("config.json"),
                        type=Path, help="configuration JSON")
    args = parser.parse_args(argv)
    as_of = args.as_of or date.today()
    try:
        config = load_config(args.config)
        audit = audit_csv(args.input, as_of, config)
        excluded, flagged = write_reports(audit, args.input, args.output, as_of)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"RecordAudit: {error}", file=sys.stderr)
        return 1

    print(f"Processed {audit.total} | Retained {len(audit.clean)} | "
          f"Excluded {excluded} | Flagged {flagged}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
