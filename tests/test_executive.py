"""Integration coverage for header aliases, the executive report and the demo."""

import csv
import hashlib
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from main import load_config
from src.normalise import FIELDS
from src.reporting import REPORT_NAMES

PROJECT = Path(__file__).resolve().parents[1]
AS_OF = "2026-12-02"
CONFIG = load_config(PROJECT / "config.json")


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def record(record_id="SYN-01", expiry="2027-02-01", status="REVIEWED", reference="SYN-CERT-01"):
    return (record_id, "0001", "1 Fictional Lantern Terrace", "EICR",
            reference, "2026-01-01", expiry, status)


class ExecutiveTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.source = self.root / "input.csv"
        self.output = self.root / "output"
        self.config = self.root / "config.json"

    def write_input(self, rows, header=FIELDS):
        with self.source.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(header)
            writer.writerows(rows)

    def run_audit(self, config=CONFIG, output=None):
        self.config.write_text(json.dumps(config), encoding="utf-8")
        return subprocess.run([
            sys.executable, str(PROJECT / "main.py"), "--input", str(self.source),
            "--output", str(output or self.output), "--as-of", AS_OF, "--config", str(self.config),
        ], cwd=self.root, capture_output=True, text=True, timeout=15)

    def report_bytes(self, output):
        return {name: (output / name).read_bytes() for name in REPORT_NAMES}

    def html(self):
        return (self.output / "audit_report.html").read_text(encoding="utf-8")

    def test_mixed_aliases_and_canonical_headers_preserve_all_reports(self):
        values = [record(expiry="2026-12-02")]
        self.write_input(values)
        self.assertEqual(self.run_audit().returncode, 0)
        canonical = self.report_bytes(self.output)
        header = (" rEcOrD Id ", "  PROPERTY_ID ", "Tenancy Property Address", "certificate_type",
                  " eICR reference ", "EICR Inspection Date", " EICR DUE DATE  ", "Review Outcome")
        self.write_input(values, header)
        original = sha256(self.source)
        other = self.root / "second"
        completed = self.run_audit(output=other)
        self.assertEqual((completed.returncode, completed.stderr), (0, ""))
        self.assertEqual(self.report_bytes(other), canonical)
        self.assertEqual(sha256(self.source), original)

    def test_absent_and_empty_aliases_only_accept_canonical_headers(self):
        absent = {key: value for key, value in CONFIG.items() if key != "column_aliases"}
        self.write_input([record()])
        self.assertEqual(self.run_audit(absent).returncode, 0)
        canonical = self.report_bytes(self.output)
        self.assertEqual(self.run_audit(dict(absent, column_aliases={})).returncode, 0)
        self.assertEqual(self.report_bytes(self.output), canonical)
        self.write_input([record()], (*FIELDS[:-1], "Review Outcome"))
        for config in (absent, dict(absent, column_aliases={})):
            with self.subTest(config=config):
                self.assertIn("Missing required headers: review_status", self.run_audit(config).stderr)

    def test_canonical_precedence_does_not_use_alias_value(self):
        self.write_input([(*record(), "Unknown", "PENDING")],
                         (*FIELDS, "Review Status", "Review Outcome"))
        self.assertEqual(self.run_audit().returncode, 0)
        with (self.output / "clean_records.csv").open(newline="", encoding="utf-8") as stream:
            clean, = list(csv.DictReader(stream))
        self.assertEqual(clean["review_status"], "REVIEWED")
        self.assertIn("No exceptions were found", self.html())

    def test_ambiguous_aliases_and_duplicate_normalised_headers_are_fatal(self):
        for headers, diagnostic in (
            ((*FIELDS[:-1], "Review Status", "Review Outcome"), "Ambiguous headers for 'review_status'"),
            ((*FIELDS, " RECORD_ID "), "duplicate headers"),
            ((*FIELDS[:-1], "Review Status", " review status "), "duplicate headers"),
        ):
            with self.subTest(headers=headers):
                self.write_input([], headers)
                completed = self.run_audit()
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(diagnostic, completed.stderr)
                self.assertFalse(self.output.exists())

    def test_invalid_and_conflicting_alias_configuration_is_fatal(self):
        self.write_input([record()])
        for aliases, diagnostic in (
            ([], "column_aliases must map"),
            ({"unknown": ["Unknown"]}, "must name a canonical field"),
            ({"record_id": "Record ID"}, "must name a canonical field and a list"),
            ({"record_id": [" "]}, "must contain nonempty strings"),
            ({"record_id": ["PROPERTY_ID"]}, "Conflicting column alias"),
            ({"record_id": ["Code"], "property_id": [" code "]}, "Conflicting column alias"),
            ({"record_id": ["Code", "code"]}, "Conflicting column alias"),
        ):
            with self.subTest(aliases=aliases):
                completed = self.run_audit(dict(CONFIG, column_aliases=aliases))
                self.assertNotEqual(completed.returncode, 0)
                self.assertIn(diagnostic, completed.stderr)
                self.assertFalse(self.output.exists())

    def test_html_kpis_sorting_and_escaping(self):
        self.write_input([
            record("<img src=x onerror=alert(1)>", "2026-12-01", "PENDING"),
            record("SYN-02", "2026-12-02", "invalid", reference="SYN-CERT-02"),
            record("SYN-03", reference="SYN-CERT-03"),
        ])
        self.assertEqual(self.run_audit().returncode, 0)
        html = self.html()
        self.assertEqual(re.findall(r"<dt>([^<]+)</dt><dd>(\d+)</dd>", html), [
            ("Total Records", "3"), ("Retained", "2"), ("Excluded", "1"),
            ("Flagged for Review", "2"), ("Expired", "1"), ("Expiring Soon", "1"),
        ])
        self.assertEqual(re.findall(r'data-source-row="(\d+)".*?<strong>([^<]+)</strong>', html),
                         [("2", "EXPIRED"), ("2", "REVIEW_PENDING"),
                          ("3", "INVALID_REVIEW_STATUS"), ("3", "EXPIRING_SOON")])
        self.assertIn("&lt;img src=x onerror=alert(1)&gt;", html)
        self.assertNotIn("<img", html)
        self.assertNotIn("Fictional Lantern Terrace", html)
        self.assertNotRegex(html, r'(?i)https?://|<script\b|<link\b|<iframe\b|@import\b|url\(')

    def test_empty_report_and_html_output_path_protection(self):
        self.write_input([])
        self.assertEqual(self.run_audit().returncode, 0)
        html = self.html()
        self.assertIn("No exceptions were found", html)
        self.assertNotIn("data-source-row", html)
        self.assertEqual(re.findall(r"<dd>(\d+)</dd>", html), ["0"] * 6)
        self.source = self.root / "protected" / "audit_report.html"
        self.source.parent.mkdir()
        self.write_input([])
        original = sha256(self.source)
        completed = self.run_audit(output=self.source.parent)
        self.assertNotEqual(completed.returncode, 0)
        self.assertIn("would overwrite the input file", completed.stderr)
        self.assertEqual(sha256(self.source), original)

    def test_demo_generates_repeatable_isolated_portfolio_reports(self):
        self.write_input([record()])
        self.output.mkdir()
        existing = self.output / "audit_report.html"
        existing.write_bytes(b"existing client report")
        original = sha256(self.source), sha256(existing)
        env = dict(os.environ, TMPDIR=str(self.root), TEMP=str(self.root), TMP=str(self.root))
        demo_paths = []
        for _ in range(2):
            completed = subprocess.run([sys.executable, str(PROJECT / "demo.py")], cwd=self.root,
                                       env=env, capture_output=True, text=True, timeout=20)
            self.assertEqual((completed.returncode, completed.stderr), (0, ""))
            self.assertIn(f"Audit reference date: {AS_OF}", completed.stdout)
            self.assertIn("generated for 100 properties", completed.stdout)
            self.assertIn("Total records processed: 400", completed.stdout)
            self.assertIn("Retained: 386 | Excluded: 14", completed.stdout)
            self.assertIn("Flagged for review: 20", completed.stdout)
            self.assertIn("Expired: 2 | Expiring soon: 1", completed.stdout)
            report = Path(completed.stdout.split("HTML executive report: ")[1].strip())
            self.assertTrue(report.is_absolute())
            self.assertEqual(report.relative_to(report.parents[1]).as_posix(), "output/audit_report.html")
            self.assertTrue(report.is_file())
            self.assertEqual({path.name for path in report.parent.iterdir()}, set(REPORT_NAMES))
            demo_paths.append(report)
        first, second = demo_paths
        self.assertNotEqual(first, second)
        self.assertEqual(self.report_bytes(first.parent), self.report_bytes(second.parent))
        self.assertEqual(sha256(first.parents[1] / "data" / "sample_records.csv"),
                         sha256(second.parents[1] / "data" / "sample_records.csv"))
        self.assertEqual((sha256(self.source), sha256(existing)), original)
