"""Write deterministic CSV, text and HTML reports."""

import csv
from collections import Counter
from dataclasses import asdict, fields
from datetime import date
from html import escape
from pathlib import Path
from tempfile import TemporaryDirectory

from .normalise import FIELDS
from .validate import EXCEPTION_DETAILS, Audit, Finding

REPORT_NAMES = ("clean_records.csv", "exceptions.csv", "summary.txt", "audit_report.html")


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


def audit_counts(audit: Audit) -> tuple[Counter, int, int]:
    counts = Counter(finding.exception_code for finding in audit.findings)
    flagged = len({finding.source_row for finding in audit.findings})
    excluded = audit.total - len(audit.clean)
    return counts, flagged, excluded


def executive_html(as_of: date, kpis: dict[str, int], findings: list[Finding]) -> str:
    cards = "\n".join(
        f'<div class="card"><dt>{label}</dt><dd>{value}</dd></div>'
        for label, value in kpis.items()
    )
    rows = []
    for finding in sorted(
        findings,
        key=lambda item: (item.source_row, item.severity != "ERROR", item.exception_code, item.field),
    ):
        severity_class = "error" if finding.severity == "ERROR" else "warning"
        rows.append(
            f'<tr data-source-row="{finding.source_row}"><td>{finding.source_row}</td>'
            f'<td>{escape(finding.record_id) or "&mdash;"}</td>'
            f'<td>{escape(finding.property_id) or "&mdash;"}</td>'
            f'<td><span class="badge {severity_class}">{escape(finding.severity)}</span></td>'
            f'<td><strong>{escape(finding.exception_code)}</strong>'
            f'<br>{escape(finding.description)}</td>'
            f'<td>{escape(finding.suggested_action)}</td></tr>'
        )
    if rows:
        table = """<div class="table-scroll" tabindex="0" role="region" aria-label="Audit exceptions">
<table>
<thead><tr><th scope="col">Source line</th><th scope="col">Record ID</th>
<th scope="col">Property ID</th><th scope="col">Severity</th>
<th scope="col">Exception</th><th scope="col">Suggested action</th></tr></thead>
<tbody>
""" + "\n".join(rows) + "\n</tbody></table></div>"
    else:
        table = '<p class="empty">No exceptions were found for this audit.</p>'

    reference = as_of.isoformat()
    return f"""<!doctype html>
<html lang="en-GB">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>RecordAudit | Executive audit report</title>
<style>
:root {{ color-scheme: light; font: 16px/1.5 system-ui, sans-serif; color: #182d39; background: #f1f5f5; }}
* {{ box-sizing: border-box; }}
body {{ margin: 0; }}
main {{ max-width: 75rem; margin: auto; padding: clamp(1rem, 4vw, 3rem); }}
header {{ border-top: .35rem solid #20766c; padding: 1.5rem 0 0; }}
.brand {{ color: #155c55; font-weight: 750; }}
h1 {{ margin: .25rem 0; font-size: clamp(1.75rem, 5vw, 2.75rem); line-height: 1.1; }}
h2 {{ margin: 1.75rem 0 .5rem; font-size: 1.25rem; }}
p {{ max-width: 72ch; margin: .65rem 0; }}
.reference, footer {{ color: #415864; }}
.kpis {{ display: grid; grid-template-columns: repeat(auto-fit, minmax(min(100%, 9rem), 1fr)); gap: .65rem; }}
.card, .empty, .table-scroll {{ background: white; border: 1px solid #cbd7d9; border-radius: .5rem; }}
.card, .empty {{ padding: .75rem 1rem; }}
.card dt {{ font-weight: 600; }}
.card dd {{ margin: .2rem 0 0; font-size: 1.85rem; font-weight: 700; font-variant-numeric: tabular-nums; }}
.table-scroll {{ overflow-x: auto; }}
table {{ width: 100%; min-width: 45rem; border-collapse: collapse; text-align: left; font-size: .9rem; }}
th, td {{ padding: .65rem; border-bottom: 1px solid #d9e2e4; vertical-align: top; overflow-wrap: anywhere; }}
th {{ background: #e3efed; }}
tr:last-child td {{ border-bottom: 0; }}
.badge {{ display: inline-block; border: 1px solid currentColor; border-radius: .35rem; padding: .05rem .32rem; font-weight: 700; }}
.error {{ color: #8b2637; background: #fff1f3; }}
.warning {{ color: #6b4b09; background: #fff6d8; }}
footer {{ border-top: 1px solid #cbd7d9; margin-top: 1.5rem; padding-top: .5rem; font-size: .9rem; }}
@media print {{
  :root {{ background: white; font-size: 10pt; }}
  main {{ padding: 0; }}
  .kpis {{ grid-template-columns: repeat(3, 1fr); }}
  .table-scroll {{ overflow: visible; }}
  table {{ min-width: 0; }}
  thead {{ display: table-header-group; }}
  tr, .card {{ break-inside: avoid; }}
}}
</style>
</head>
<body>
<main>
<header>
<span class="brand">RecordAudit</span>
<h1>Executive audit report</h1>
<p class="reference">Audit reference date <time datetime="{reference}">{reference}</time></p>
</header>
<section aria-labelledby="summary">
<h2 id="summary">Executive summary</h2>
<p>{kpis["Total Records"]} nonblank input records were processed. {kpis["Flagged for Review"]}
records had at least one finding. Retained records can carry warnings, and expiry counts
include findings on excluded records.</p>
<dl class="kpis">
{cards}
</dl>
</section>
<section aria-labelledby="exceptions">
<h2 id="exceptions">Exceptions</h2>
{table}
</section>
<footer><p>This report identifies data-quality and compliance-record issues. It does not
constitute legal certification. Findings and renewal decisions require human review.</p></footer>
</main>
</body>
</html>
"""


def write_reports(audit: Audit, source: Path, output: Path, as_of: date) -> tuple[int, int]:
    targets = [output / name for name in REPORT_NAMES]
    for target in targets:
        if target.resolve() == source.resolve() or (target.exists() and target.samefile(source)):
            raise ValueError(f"Report path would overwrite the input file: {target}")
        if target.exists() and not target.is_file():
            raise ValueError(f"Report path is not a file: {target}")

    output.mkdir(parents=True, exist_ok=True)
    counts, flagged, excluded = audit_counts(audit)
    severities = Counter(finding.severity for finding in audit.findings)
    kpis = {
        "Total Records": audit.total,
        "Retained": len(audit.clean),
        "Excluded": excluded,
        "Flagged for Review": flagged,
        "Expired": counts["EXPIRED"],
        "Expiring Soon": counts["EXPIRING_SOON"],
    }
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
        clean, exceptions, summary, html = (Path(staging) / name for name in REPORT_NAMES)
        write_csv(clean, FIELDS, audit.clean)
        write_csv(exceptions, [field.name for field in fields(Finding)],
                  (asdict(finding) for finding in audit.findings))
        summary.write_text("\n".join(lines), encoding="utf-8", newline="\n")
        html.write_text(executive_html(as_of, kpis, audit.findings), encoding="utf-8", newline="\n")
        for report, target in zip((clean, exceptions, summary, html), targets):
            report.replace(target)
    return excluded, flagged
