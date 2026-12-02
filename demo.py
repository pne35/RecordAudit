"""Run a repeatable synthetic portfolio audit in a fresh local directory."""

import sys
from pathlib import Path
from tempfile import mkdtemp

from generate_sample import REFERENCE_DATE, generate_sample
from main import load_config
from src.reporting import REPORT_NAMES, audit_counts, write_reports
from src.validate import audit_csv


def main() -> int:
    try:
        workspace = Path(mkdtemp(prefix="recordaudit-demo-")).resolve()
        source = workspace / "data" / "sample_records.csv"
        output = workspace / "output"
        generate_sample(source, property_count=100)
        config = load_config(Path(__file__).resolve().with_name("config.json"))
        audit = audit_csv(source, REFERENCE_DATE, config)
        excluded, flagged = write_reports(audit, source, output, REFERENCE_DATE)
        counts, _, _ = audit_counts(audit)
    except (OSError, ValueError, RuntimeError) as error:
        print(f"RecordAudit demo: {error}", file=sys.stderr)
        return 1

    print(f"Synthetic dataset generated for {audit.property_count} properties: {source}")
    print(f"Audit reference date: {REFERENCE_DATE.isoformat()}")
    print(f"Total records processed: {audit.total}")
    print(f"Retained: {len(audit.clean)} | Excluded: {excluded}")
    print(f"Flagged for review: {flagged}")
    print(f"Expired: {counts['EXPIRED']} | Expiring soon: {counts['EXPIRING_SOON']}")
    print("Generated output files: " + ", ".join(REPORT_NAMES))
    print(f"HTML executive report: {output / 'audit_report.html'}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
