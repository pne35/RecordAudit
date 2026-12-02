# RecordAudit

## Overview

RecordAudit is a lightweight, offline proof of concept for UK residential property certificate registers. It shows how landlords and property management teams can automate repetitive spreadsheet checks, track recorded renewal dates and produce a review queue.

## Synthetic data and compliance notice

> All sample records are synthetic. RecordAudit is an administrative record validation and exception-reporting proof of concept, not a certified compliance system. It does not verify document authenticity, determine statutory obligations or establish legal compliance. All flagged records and renewal decisions require appropriate human review.

## Key features

- Normalises CSV values and flags missing fields, invalid values, exact duplicates and conflicting record IDs.
- Flags expired and upcoming recorded dates using configurable warning thresholds.
- Surfaces pending reviews, outstanding actions and possible duplicate certificates for human follow-up.
- Produces deterministic reports locally with the Python standard library and preserves the source CSV.

## Quick start

Use Python 3.10 or newer. Once Python and the project files are available, the demo requires no pip installation, API key, account, paid service or internet connection. From the project root, run:

```bash
python --version
python generate_sample.py
python main.py --input data/sample_records.csv --output output --as-of 2026-12-02
python -m unittest discover -s tests -v
```

The generator replaces the bundled sample with 100 synthetic certificate rows and two blank rows. The CLI requires `--input`. It defaults to `output` under the working directory and loads `config.json` beside `main.py` unless you supply `--config`. Exit code 0 means reports were written, including runs with findings. Fatal errors return a nonzero code.

## One-command demo

Run `python demo.py` from the project root. It generates a fixed-seed synthetic portfolio with 100 properties and 400 records, audits it as of 2 December 2026, and prints the exact absolute path to `output/audit_report.html`. Open that file in a browser to view or print it offline. The demo does not launch a browser.

Each run keeps its dataset and reports in a new `recordaudit-demo-*` folder under the system temporary directory, separate from the project's existing inputs and outputs. Demo folders persist for inspection. You can remove a demo folder once you no longer need it.

## Input schema

Use UTF-8 CSV with an optional BOM. The property schema replaces the earlier employee schema. All eight headers and their values are required. Headers can appear in any order, and additional named columns are ignored.

| Field | Meaning |
| --- | --- |
| `record_id` | Certificate record identifier |
| `property_id` | Identifier shared by records for the same property |
| `property_address` | Synthetic residential address |
| `certificate_type` | Tracked document category |
| `certificate_reference` | Reference from the certificate or document |
| `issue_date` | Recorded issue date |
| `expiry_date` | Supplied expiry or renewal date |
| `review_status` | Human review status recorded in the input |

- **Categories** are `GAS_SAFETY`, `EICR`, `EPC`, `FIRE_RISK_ASSESSMENT` and `OTHER`. The tool accepts explicit aliases such as Gas Safety Certificate and Electrical Installation Condition Report. These categories describe documents the tool can track. Applicability requires human assessment.
- **Statuses** are `PENDING`, `REVIEWED` and `ACTION_REQUIRED`. The tool also accepts Action Required. Categories and statuses are case-insensitive.
- **Dates** accept `YYYY-MM-DD`, `DD/MM/YYYY`, `DD-MM-YYYY` and `YYYY/MM/DD`. UK day-first parsing makes `03/04/2026` 3 April. Dates are exported in ISO format.
- **Configuration** lists the fixed required fields, categories and statuses. Set `expiry_warning_days` to a non-negative integer, with 30 in the bundled config. Optional `certificate_warning_days` overrides the threshold for canonical categories, for example `{"EPC": 45}`. Other categories use the default.

### Header mapping

To adapt a CSV export, copy `config.json` to a local configuration file and replace its `column_aliases` object. For example, this JSON shows the top-level mapping to add to that copy while retaining the other settings.

```json
{
  "column_aliases": {
    "property_id": ["Property Ref", "Unit Reference"],
    "property_address": ["Tenancy Property Address"],
    "certificate_reference": ["Gas Safety Certificate Number", "EICR Reference", "EPC Report Reference Number"],
    "expiry_date": ["Gas Safety Expiry Date", "EICR Due Date", "EPC Expiry Date"]
  }
}
```

Pass the copy with `--config path/to/local-config.json`. The bundled config also supports aliases for record IDs, document categories, issue dates and review statuses. Matching trims surrounding whitespace and ignores case. Canonical headers take precedence when both a canonical header and one or more aliases are present. If no canonical header is present, supply exactly one matching alias. Duplicate normalised headers and aliases assigned to multiple fields or reserved as canonical headers cause a fatal error. Omitting the mapping or setting it to `{}` requires canonical headers.

Each row still represents one certificate. A wide export with separate Gas Safety, EICR and EPC columns needs to be reshaped to one certificate per row before import. Aliases do not infer categories or supply missing fields.

## Validation rules

- Surrounding whitespace is trimmed, repeated address whitespace is collapsed, and identifiers and references preserve their case and leading zeros. Empty required fields, impossible or unsupported dates, future issue dates, and expiry before issue are errors. Rows of the wrong width are errors, and blank rows are counted separately.
- Recorded expiry before `--as-of` is expired. Expiry from the reference date through the applicable threshold is expiring soon, inclusive. With a 30-day threshold and a reference date of 2 December 2026, the warning window runs through 1 January 2027.
- The first complete occurrence of an exact normalised match is eligible for retention. Later matches are errors. Conflicting values under one record ID quarantine the matching occurrences. Different IDs sharing the same property, category and reference receive a possible-duplicate warning. Historical certificates with distinct references can coexist.
- `ERROR` findings exclude records from the clean CSV. `WARNING` findings flag records for review while allowing records with no errors to remain. Input statuses `PENDING` and `ACTION_REQUIRED` produce warnings. `REVIEWED` records go through every validation rule.

## Generated outputs

| Report | What to review |
| --- | --- |
| `output/clean_records.csv` | Normalised records that passed the implemented error checks, including warning-only records. Document accuracy and legal status still require independent review. |
| `output/exceptions.csv` | One finding per row, with its source line, severity, code, original value and suggested action. Each finding starts at `PENDING`, independently of the input status. |
| `output/summary.txt` | Distinct identifiable properties, retained and excluded records, source rows requiring review, and counts by exception code, severity and certificate type. A source row may have several findings. |

The four generated reports are ignored by Git and can be reproduced locally. Investigate findings against the source CSV and original documents before deciding on corrections or renewals.

The fourth report, `output/audit_report.html`, is a standalone executive dashboard. Open it directly in a browser. It uses inline CSS and needs no internet connection, external assets or JavaScript. To minimise disclosure, its table includes record and property IDs, severity, exception and suggested action. Addresses, certificate references and original field values stay in the CSV reports.

| KPI | Meaning |
| --- | --- |
| Total Records | Nonblank input records, including malformed rows. |
| Retained | Records with no errors, including warning-only records. |
| Excluded | Records with one or more errors. |
| Flagged for Review | Distinct source rows with at least one finding. |
| Expired | Records flagged as expired on the audit date, including excluded records. |
| Expiring Soon | Records in the applicable warning window, including excluded records. |

Flagged and expiry counts can overlap with retained or excluded records. The exception table shows one row per finding, ordered by source line, severity, exception code and field.

## Architecture

```text
RecordAudit/
├── main.py
├── config.json
├── generate_sample.py
├── demo.py
├── README.md
├── .gitignore
├── src/
│   ├── __init__.py
│   ├── normalise.py
│   ├── validate.py
│   └── reporting.py
├── tests/
│   ├── __init__.py
│   ├── test_pipeline.py
│   └── test_executive.py
├── data/sample_records.csv
└── output/.gitkeep
```

`main.py` handles the CLI and configuration. `generate_sample.py` builds repeatable synthetic data. `demo.py` runs the isolated portfolio demonstration. `normalise.py` defines the schema and cleans fields. `validate.py` reads CSV rows, applies checks and collects findings. `reporting.py` writes the CSVs, text summary and HTML dashboard.

CSV input → normalisation → validation → reporting → human review.

## Determinism and data integrity

The same input filename and bytes, configuration and explicit reference date produce byte-identical reports. The summary includes the input filename. Reports keep stable source-based ordering. Repeated demos use different temporary folders and produce the same report bytes. Omitting `--as-of` uses the local date, so results can change between days. Auditing preserves the source file, leaves missing values unresolved and makes no external requests. CSV reports prefix potentially formula-like text with an apostrophe.

## Testing

Run `python -m unittest discover -s tests -v`. The 38 tests cover normalisation, header aliases, CSV structure, expiry boundaries, duplicates, CSV and HTML reporting, CLI behaviour, demo isolation, deterministic output and source-file integrity.

## Known limitations

Input is CSV only, with a fixed property schema and four date formats. The tool uses supplied dates and provides no certificate authenticity checks, automated determination of statutory obligations, notifications, authentication or multi-user functionality. Testing uses synthetic data only. Legal compliance and production readiness require separate assessment.

## Licence

RecordAudit is released under the MIT License. See [LICENSE](LICENSE) for details.
