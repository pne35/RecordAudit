"""Write deterministic CSV and text reports."""

import csv
from collections import Counter
from dataclasses import asdict, fields
from datetime import date
from pathlib import Path
from tempfile import TemporaryDirectory

from .normalise import FIELDS
from .validate import EXCEPTION_DETAILS, Audit, Finding

REPORT_NAMES = ("clean_records.csv", "exceptions.csv", "summary.txt")


def spreadsheet_safe(value):
    if isinstance(value, str) and value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def write_csv(path, fieldnames, rows):
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fieldnames, lineterminator="\r\n")
        writer.writeheader()
        for row in rows:
            writer.writerow({key: spreadsheet_safe(value) for key, value in row.items()})


def write_reports(audit: Audit, source: Path, output: Path, as_of: date) -> tuple[int, int]:
    targets = [output / name for name in REPORT_NAMES]
    for target in targets:
        if target.resolve() == source.resolve() or (target.exists() and target.samefile(source)):
            raise ValueError(f"Report path would overwrite the input file: {target}")
        if target.exists() and not target.is_file():
            raise ValueError(f"Report path is not a file: {target}")

    output.mkdir(parents=True, exist_ok=True)
    counts = Counter(finding.exception_code for finding in audit.findings)
    severities = Counter(finding.severity for finding in audit.findings)
    flagged = len({finding.source_row for finding in audit.findings})
    excluded = audit.total - len(audit.clean)
    lines = [
        f"Reference date: {as_of.isoformat()}",
        f"Input filename: {source.name}",
        f"Total nonblank input records: {audit.total}",
        f"Blank rows skipped: {audit.blanks}",
        f"Unique identifiable properties: {audit.property_count}",
        f"Records retained: {len(audit.clean)}",
        f"Records excluded: {excluded}",
        f"Unique records requiring review: {flagged}",
        f"Expired certificate records: {counts['EXPIRED']}",
        f"Expiring-soon certificate records: {counts['EXPIRING_SOON']}",
        f"Total exceptions: {len(audit.findings)}",
        "",
        "Counts by exception code",
        *(f"{code}: {counts[code]}" for code in EXCEPTION_DETAILS),
        "",
        "Counts by severity",
        *(f"{severity}: {severities[severity]}" for severity in ("ERROR", "WARNING")),
        "",
        "Input record counts by certificate type (rows with the expected field count)",
        *(f"{category}: {count}" for category, count in audit.certificate_counts.items()),
        "",
        "All flagged records and renewal decisions require human review.",
        "Expiry counts include warnings on excluded rows and reflect supplied tracking dates.",
        "",
    ]
    with TemporaryDirectory(dir=output) as staging:
        clean, exceptions, summary = (Path(staging) / name for name in REPORT_NAMES)
        write_csv(clean, FIELDS, audit.clean)
        write_csv(exceptions, [field.name for field in fields(Finding)],
                  (asdict(finding) for finding in audit.findings))
        summary.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        for report, target in zip((clean, exceptions, summary), targets):
            report.replace(target)
    return excluded, flagged
