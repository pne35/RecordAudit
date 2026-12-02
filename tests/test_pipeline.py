import csv
import io
import json
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import date, timedelta
from pathlib import Path

from generate_sample import generate_sample
from main import load_config, main
from src.normalise import FIELDS, normalise_date, normalise_record
from src.reporting import REPORT_NAMES
from src.validate import audit_csv

AS_OF = date(2026, 12, 2)
PROJECT = Path(__file__).resolve().parents[1]
CONFIG = load_config(PROJECT / "config.json")


def record(record_id="SYN-001", /, **changes):
    values = dict(zip(FIELDS, [
        record_id, "0001", "1 Fictional Lantern Terrace", "GAS_SAFETY",
        f"FICTIONAL-{record_id}", "2026-01-01", "2027-02-01", "REVIEWED",
    ]))
    values.update(changes)
    return [values[field] for field in FIELDS]


class NormalisationTests(unittest.TestCase):
    def test_supported_date_formats(self):
        for value in ("2026-12-02", "02/12/2026", "02-12-2026", "2026/12/02"):
            with self.subTest(value=value):
                self.assertEqual(normalise_date(value), "2026-12-02")

    def test_calendar_and_strict_day_first(self):
        self.assertEqual(normalise_date("29/02/2024"), "2024-02-29")
        self.assertEqual(normalise_date("03/04/2026"), "2026-04-03")
        for value in ("29/02/2026", "31/04/2026", "12/31/2026", "2026.12.02", "2/12/2026"):
            with self.subTest(value=value), self.assertRaises(ValueError):
                normalise_date(value)

    def test_whitespace_address_case_identifiers_and_aliases(self):
        values = record(" 0007 ", property_id=" 0001 ", property_address="  Fictional \t McLane ",
                        certificate_reference=" 000003 ", certificate_type=" gas  Safety Certificate ",
                        review_status=" action required ")
        result, invalid = normalise_record(dict(zip(FIELDS, values)))
        self.assertEqual(list(result.values()), [
            "0007", "0001", "Fictional McLane", "GAS_SAFETY", "000003",
            "2026-01-01", "2027-02-01", "ACTION_REQUIRED",
        ])
        self.assertEqual(invalid, [])
        for value, expected in (
            ("Electrical Installation Condition Report", "EICR"), ("epc", "EPC"),
            ("Energy Performance Certificate", "EPC"), ("Fire Risk Assessment", "FIRE_RISK_ASSESSMENT"),
            ("other", "OTHER"),
        ):
            with self.subTest(value=value):
                normalised, _ = normalise_record(dict(zip(FIELDS, record(certificate_type=value))))
                self.assertEqual(normalised["certificate_type"], expected)


class PipelineTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "input.csv"
        self.output = self.root / "nested" / "output"

    def write_input(self, rows, header=FIELDS, encoding="utf-8"):
        with self.source.open("w", encoding=encoding, newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def run_cli(self, *args, output=None):
        stdout, stderr = io.StringIO(), io.StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            status = main([
                "--input", str(self.source), "--output", str(output or self.output),
                "--as-of", AS_OF.isoformat(), *args,
            ])
        return status, stdout.getvalue(), stderr.getvalue()

    def report_csv(self, name):
        with (self.output / name).open(encoding="utf-8", newline="") as stream:
            return list(csv.DictReader(stream))

    def test_missing_fields_unknown_category_and_multiple_exceptions(self):
        self.write_input([record(property_address=" ", certificate_type="Safety", issue_date="31/02/2026")])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(
            {(item.exception_code, item.field) for item in audit.findings},
            {("MISSING_FIELD", "property_address"), ("INVALID_CERTIFICATE_TYPE", "certificate_type"),
             ("INVALID_DATE", "issue_date")},
        )
        self.assertEqual(audit.clean, [])

    def test_normalised_exact_duplicate_keeps_first(self):
        self.write_input([record(), record(certificate_type=" gas safety certificate ", issue_date="01/01/2026", review_status=" reviewed ")])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(len(audit.clean), 1)
        self.assertEqual([(item.source_row, item.exception_code) for item in audit.findings],
                         [(3, "DUPLICATE_RECORD")])

    def test_conflicting_id_quarantines_every_occurrence(self):
        self.write_input([record(), record(), record(property_address="2 Fictional Lantern Terrace"), record("SYN-002")])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual([row["record_id"] for row in audit.clean], ["SYN-002"])
        self.assertEqual([item.source_row for item in audit.findings
                          if item.exception_code == "CONFLICTING_ID"], [2, 3, 4])
        self.assertIn("DUPLICATE_RECORD", [item.exception_code for item in audit.findings])

    def test_malformed_blank_and_multiline_rows(self):
        self.write_input([[], record(property_address="Fictional\nLane"), record()[:-1],
                          record() + ["extra"], [" "] * len(FIELDS)], encoding="utf-8-sig")
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual((audit.total, audit.blanks, len(audit.clean)), (3, 2, 1))
        self.assertEqual(audit.clean[0]["property_address"], "Fictional Lane")
        self.assertEqual([(item.source_row, item.exception_code) for item in audit.findings],
                         [(5, "MALFORMED_ROW"), (6, "MALFORMED_ROW")])

    def test_invalid_range_and_warning_can_coexist(self):
        self.write_input([record(issue_date="2026-12-02", expiry_date="2026-12-01")])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual([(item.severity, item.exception_code) for item in audit.findings],
                         [("ERROR", "INVALID_DATE_RANGE"), ("WARNING", "EXPIRED")])

    def test_expiry_boundaries_and_custom_threshold(self):
        self.write_input([record(str(days), expiry_date=(AS_OF + timedelta(days=days)).isoformat())
                          for days in (-1, 0, 1, 29, 30, 31)])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(len(audit.clean), 6)
        self.assertEqual([(item.record_id, item.exception_code) for item in audit.findings],
                         [("-1", "EXPIRED"), ("0", "EXPIRING_SOON"), ("1", "EXPIRING_SOON"),
                          ("29", "EXPIRING_SOON"), ("30", "EXPIRING_SOON")])
        config = self.root / "custom.json"
        for days, expected_ids in ((0, ["'-1", "0"]), (1, ["'-1", "0", "1"])):
            with self.subTest(days=days):
                config.write_text(json.dumps(dict(CONFIG, expiry_warning_days=days)), encoding="utf-8")
                self.assertEqual(self.run_cli("--config", str(config))[0], 0)
                self.assertEqual([row["record_id"] for row in self.report_csv("exceptions.csv")],
                                 expected_ids)

    def test_formula_protection_and_source_bytes(self):
        self.write_input([record("=id", property_address="+Lane", property_id="-Plot",
                                 certificate_reference="@Reference"),
                          record("@bad", certificate_type="  =formula")], encoding="utf-8-sig")
        before = self.source.read_bytes()
        self.assertEqual(self.run_cli()[0], 0)
        clean, = self.report_csv("clean_records.csv")
        self.assertEqual([clean[field] for field in ("record_id", "property_address", "property_id",
                                                     "certificate_reference")],
                         ["'=id", "'+Lane", "'-Plot", "'@Reference"])
        exception, = self.report_csv("exceptions.csv")
        self.assertEqual(exception["record_id"], "'@bad")
        self.assertEqual(exception["original_value"], "'  =formula")
        self.assertEqual(exception["review_status"], "PENDING")
        self.assertEqual(self.source.read_bytes(), before)

    def test_missing_file_and_headers(self):
        status, _, error = self.run_cli()
        self.assertNotEqual(status, 0)
        self.assertIn("input.csv", error)
        self.write_input([], header=FIELDS[:-1])
        status, _, error = self.run_cli()
        self.assertNotEqual(status, 0)
        self.assertIn("Missing required headers: review_status", error)
        self.assertFalse(self.output.exists())

    def test_fatal_csv_syntax(self):
        self.source.write_text(",".join(FIELDS) + '\n"unterminated\n', encoding="utf-8")
        completed = subprocess.run([
            sys.executable, str(PROJECT / "main.py"), "--input", str(self.source),
            "--output", str(self.output), "--as-of", AS_OF.isoformat(),
        ], cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("CSV parsing failed near line 2", completed.stderr)
        self.assertFalse(self.output.exists())

    def test_invalid_configuration(self):
        config = self.root / "custom.json"
        self.write_input([record()])
        cases = [
            (json.dumps(dict(CONFIG, expiry_warning_days=value)), "non-negative integer")
            for value in (True, -1, 1.5, "30", None)
        ]
        cases.extend([
            ("{}", "missing or unknown settings"),
            ("[]", "missing or unknown settings"),
            (json.dumps(dict(CONFIG, unknown=1)), "missing or unknown settings"),
            (json.dumps(dict(CONFIG, required_fields=list(FIELDS[:-1]))), "required_fields"),
            (json.dumps(dict(CONFIG, accepted_certificate_types=["UNKNOWN"])), "accepted_certificate_types"),
            (json.dumps(dict(CONFIG, accepted_review_statuses=["REVIEWED"])), "accepted_review_statuses"),
            (json.dumps(dict(CONFIG, certificate_warning_days=[])), "must map"),
            (json.dumps(dict(CONFIG, certificate_warning_days={"UNKNOWN": 10})), "Unknown certificate type"),
            (json.dumps(dict(CONFIG, certificate_warning_days={"EPC": True})), "non-negative integer"),
            ("{", "Expecting property name"),
        ])
        for content, message in cases:
            with self.subTest(content=content):
                config.write_text(content, encoding="utf-8")
                status, _, error = self.run_cli("--config", str(config))
                self.assertNotEqual(status, 0)
                self.assertIn(message, error)
                self.assertFalse(self.output.exists())

    def test_output_cannot_overwrite_input(self):
        self.source = self.root / "clean_records.csv"
        self.write_input([record()])
        before = self.source.read_bytes()
        status, _, error = self.run_cli(output=self.root)
        self.assertNotEqual(status, 0)
        self.assertIn("would overwrite the input", error)
        self.assertEqual(self.source.read_bytes(), before)

    def test_summary_counts_and_deterministic_output(self):
        self.write_input([record(), record("SYN-002", expiry_date="2026-12-01"),
                          record("SYN-003", property_id="0002", review_status="invalid", expiry_date="2026-12-02"), []])
        before = self.source.read_bytes()
        config = self.root / "config.json"
        config.write_text(json.dumps(CONFIG), encoding="utf-8")
        command = [
            sys.executable, str(PROJECT / "main.py"), "--input", str(self.source),
            "--output", str(self.output), "--as-of", AS_OF.isoformat(), "--config", str(config),
        ]
        completed = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual((completed.returncode, completed.stderr), (0, ""))
        self.assertEqual(completed.stdout.strip(), "Processed 3 | Retained 2 | Excluded 1 | Flagged 2")
        self.assertEqual([row["record_id"] for row in self.report_csv("clean_records.csv")],
                         ["SYN-001", "SYN-002"])
        summary = (self.output / "summary.txt").read_text(encoding="utf-8").splitlines()
        for expected in (
            "Reference date: 2026-12-02", "Input filename: input.csv",
            "Total nonblank input records: 3", "Blank rows skipped: 1",
            "Unique identifiable properties: 2", "Records retained: 2", "Unique records requiring review: 2",
            "Records excluded: 1", "Expired certificate records: 1",
            "Expiring-soon certificate records: 1", "Total exceptions: 3", "DUPLICATE_RECORD: 0",
            "GAS_SAFETY: 3", "EICR: 0", "ERROR: 1", "WARNING: 2",
        ):
            self.assertIn(expected, summary)
        reports = [(self.output / name).read_bytes() for name in REPORT_NAMES]
        self.assertEqual(self.source.read_bytes(), before)
        second_output = self.root / "second_output"
        command[command.index("--output") + 1] = str(second_output)
        completed = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=15)
        self.assertEqual((completed.returncode, completed.stderr), (0, ""))
        for name, content in zip(REPORT_NAMES, reports):
            with self.subTest(report=name):
                self.assertEqual((second_output / name).read_bytes(), content)
        self.assertEqual(self.source.read_bytes(), before)

    def test_empty_file_has_no_required_headers(self):
        self.source.write_bytes(b"")
        status, stdout, error = self.run_cli()
        self.assertNotEqual(status, 0)
        self.assertEqual(stdout, "")
        self.assertIn("Missing required headers: " + ", ".join(FIELDS), error)
        self.assertFalse(self.output.exists())

    def test_header_only_file_produces_zero_count_reports(self):
        self.write_input([])
        self.assertEqual(self.run_cli(), (0, "Processed 0 | Retained 0 | Excluded 0 | Flagged 0\n", ""))
        self.assertEqual(self.report_csv("clean_records.csv"), [])
        self.assertEqual(self.report_csv("exceptions.csv"), [])
        summary = (self.output / "summary.txt").read_text(encoding="utf-8").splitlines()
        for label in ("Total nonblank input records", "Blank rows skipped", "Total exceptions"):
            self.assertIn(f"{label}: 0", summary)

    def test_invalid_header_names_abort(self):
        cases = (
            ((*FIELDS, ""), "empty header"),
            ((*FIELDS, "  "), "empty header"),
            ((*FIELDS, " record_id "), "duplicate headers"),
            ((*FIELDS[:-1], "expires"), "Missing required headers: review_status"),
        )
        for index, (header, message) in enumerate(cases):
            with self.subTest(header=header):
                self.write_input([], header=header)
                output = self.root / f"invalid_header_{index}"
                status, _, error = self.run_cli(output=output)
                self.assertNotEqual(status, 0)
                self.assertIn(message, error)
                self.assertFalse(output.exists())

    def test_reordered_headers_with_extra_column_and_quoted_commas(self):
        values = record(property_address="Fictional Lane, Imaginary Borough", certificate_reference="SYN,001")
        header = ("notes", *reversed(FIELDS))
        self.write_input([["ignored", *reversed(values)]], header=header, encoding="utf-8-sig")
        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual(self.report_csv("clean_records.csv"), [dict(zip(FIELDS, values))])
        self.assertEqual(self.report_csv("exceptions.csv"), [])

    def test_whitespace_only_lines_are_blank_but_wrong_width_delimited_rows_are_malformed(self):
        self.write_input([[], [" \t "], [" "] * len(FIELDS), ["", ""], [" "] * (len(FIELDS) + 1)])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual((audit.total, audit.blanks, audit.clean), (2, 3, []))
        self.assertEqual([(item.source_row, item.exception_code) for item in audit.findings],
                         [(5, "MALFORMED_ROW"), (6, "MALFORMED_ROW")])

    def test_empty_dates_are_missing_fields_and_are_never_fabricated(self):
        self.write_input([record(issue_date="", expiry_date=" \t ")])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(audit.clean, [])
        self.assertEqual([(item.exception_code, item.field, item.original_value)
                          for item in audit.findings],
                         [("MISSING_FIELD", "issue_date", ""), ("MISSING_FIELD", "expiry_date", " \t ")])

    def test_identical_raw_duplicates_detected_after_intervening_record(self):
        first = record()
        second = record("SYN-002")
        self.write_input([first, second, first])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(audit.clean, [dict(zip(FIELDS, row)) for row in (first, second)])
        self.assertEqual([(item.source_row, item.exception_code) for item in audit.findings],
                         [(4, "DUPLICATE_RECORD")])

    def test_repeated_invalid_records_still_report_validation_errors_in_order(self):
        invalid = record(review_status="invalid", expiry_date="2026-12-02")
        self.write_input([invalid, record("SYN-002"), invalid])
        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual([row["record_id"] for row in self.report_csv("clean_records.csv")], ["SYN-002"])
        findings = self.report_csv("exceptions.csv")
        self.assertEqual([(item["source_row"], item["exception_code"]) for item in findings],
                         [("2", "INVALID_REVIEW_STATUS"), ("2", "EXPIRING_SOON"),
                          ("4", "INVALID_REVIEW_STATUS"), ("4", "EXPIRING_SOON"), ("4", "DUPLICATE_RECORD")])
        self.assertEqual({item["review_status"] for item in findings}, {"PENDING"})

    def test_malformed_first_occurrence_does_not_displace_structurally_valid_record(self):
        valid = record()
        self.write_input([valid + ["extra"], valid, valid])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(audit.clean, [dict(zip(FIELDS, valid))])
        self.assertEqual([(item.source_row, item.exception_code) for item in audit.findings],
                         [(2, "MALFORMED_ROW"), (4, "DUPLICATE_RECORD")])

    def test_sample_generation_is_repeatable_and_exercises_all_exception_codes(self):
        first, second = self.root / "first.csv", self.root / "second.csv"
        generate_sample(first)
        generate_sample(second)
        self.assertEqual(first.read_bytes(), second.read_bytes())
        audit = audit_csv(first, AS_OF, CONFIG)
        self.assertEqual((audit.total, audit.blanks, len(audit.clean)), (100, 2, 86))
        self.assertEqual({item.exception_code for item in audit.findings}, {
            "MISSING_FIELD", "INVALID_DATE", "INVALID_DATE_RANGE", "INVALID_CERTIFICATE_TYPE",
            "INVALID_REVIEW_STATUS", "FUTURE_ISSUE_DATE", "MALFORMED_ROW", "DUPLICATE_RECORD",
            "CONFLICTING_ID", "EXPIRED", "EXPIRING_SOON", "REVIEW_PENDING",
            "REVIEW_ACTION_REQUIRED", "POSSIBLE_DUPLICATE_CERTIFICATE",
        })


    def test_every_property_field_is_required(self):
        self.write_input([record(f"SYN-{index}", **{field: " "})
                          for index, field in enumerate(FIELDS)])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual(audit.clean, [])
        self.assertEqual(
            [(item.source_row, item.severity, item.exception_code, item.field, item.original_value)
             for item in audit.findings],
            [(index + 2, "ERROR", "MISSING_FIELD", field, " ")
             for index, field in enumerate(FIELDS)],
        )

    def test_review_status_warnings_preserve_clean_status_and_report_status_is_independent(self):
        self.write_input([
            record("SYN-001", review_status=" pending "),
            record("SYN-002", review_status="action required"),
            record("SYN-003", review_status="REVIEWED", expiry_date="2026-12-01"),
            record("SYN-004", review_status="unknown"),
        ])
        self.assertEqual(self.run_cli()[0], 0)
        self.assertEqual([row["review_status"] for row in self.report_csv("clean_records.csv")],
                         ["PENDING", "ACTION_REQUIRED", "REVIEWED"])
        exceptions = self.report_csv("exceptions.csv")
        self.assertEqual([(row["exception_code"], row["severity"], row["review_status"])
                          for row in exceptions],
                         [("REVIEW_PENDING", "WARNING", "PENDING"),
                          ("REVIEW_ACTION_REQUIRED", "WARNING", "PENDING"),
                          ("EXPIRED", "WARNING", "PENDING"),
                          ("INVALID_REVIEW_STATUS", "ERROR", "PENDING")])
        self.assertEqual(exceptions[1]["original_value"], "action required")
        self.assertEqual({row["property_id"] for row in exceptions}, {"0001"})
        self.assertEqual(tuple(exceptions[0]), (
            "source_row", "record_id", "property_id", "property_address", "certificate_type",
            "certificate_reference", "severity", "exception_code", "field", "original_value",
            "description", "suggested_action", "review_status",
        ))

    def test_reviewed_future_issue_is_an_error_even_without_expiry(self):
        self.write_input([
            record("SYN-001", issue_date="03/12/2026", expiry_date=""),
            record("SYN-002", issue_date="2026-12-02"),
        ])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual([row["record_id"] for row in audit.clean], ["SYN-002"])
        self.assertEqual([(item.exception_code, item.severity) for item in audit.findings],
                         [("MISSING_FIELD", "ERROR"), ("FUTURE_ISSUE_DATE", "ERROR")])

    def test_certificate_thresholds_use_canonical_category_and_fall_back_to_default(self):
        self.write_input([
            record("SYN-001", certificate_type="Gas Safety Certificate", expiry_date="2026-12-03"),
            record("SYN-002", certificate_type="GAS_SAFETY", expiry_date="2026-12-02"),
            record("SYN-003", certificate_type="eicr", expiry_date="2027-01-02"),
            record("SYN-004", certificate_type="epc", expiry_date="2027-01-01"),
            record("SYN-005", certificate_type="epc", expiry_date="2027-01-02"),
        ])
        config = self.root / "property_config.json"
        config.write_text(json.dumps(dict(CONFIG, certificate_warning_days={"GAS_SAFETY": 0, "EICR": 45})),
                          encoding="utf-8")
        self.assertEqual(self.run_cli("--config", str(config))[0], 0)
        self.assertEqual([(row["record_id"], row["exception_code"]) for row in self.report_csv("exceptions.csv")],
                         [(record_id, "EXPIRING_SOON") for record_id in ("SYN-002", "SYN-003", "SYN-004")])

    def test_possible_duplicates_are_retained_but_historical_references_stay_distinct(self):
        self.write_input([
            record("SYN-001", certificate_reference=" 000003 "),
            record("SYN-002", certificate_reference="000004", expiry_date="2026-10-01"),
            record("SYN-003", certificate_type="gas safety certificate", certificate_reference="000003"),
            record("SYN-004", property_id="0002", certificate_reference="000003"),
            record("SYN-005", certificate_type="EICR", certificate_reference="000003"),
        ])
        audit = audit_csv(self.source, AS_OF, CONFIG)
        self.assertEqual([row["record_id"] for row in audit.clean],
                         ["SYN-001", "SYN-002", "SYN-003", "SYN-004", "SYN-005"])
        self.assertEqual([(item.record_id, item.severity, item.exception_code) for item in audit.findings],
                         [("SYN-001", "WARNING", "POSSIBLE_DUPLICATE_CERTIFICATE"),
                          ("SYN-002", "WARNING", "EXPIRED"),
                          ("SYN-003", "WARNING", "POSSIBLE_DUPLICATE_CERTIFICATE")])

