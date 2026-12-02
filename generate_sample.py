"""Generate 100 nonblank synthetic property rows plus blank rows."""

import csv
import random
from datetime import date, timedelta
from pathlib import Path

from src.normalise import CERTIFICATE_TYPES, FIELDS

REFERENCE_DATE = date(2026, 12, 2)
FORMATS = ("%Y-%m-%d", "%d/%m/%Y", "%d-%m-%Y", "%Y/%m/%d")


def generate_sample(path: Path, property_count: int = 25):
    rng = random.Random(20261202)
    rows = []
    for number in range(1, property_count * 4 + 1):
        property_number = (number - 1) // 4 + 1
        issue = REFERENCE_DATE - timedelta(days=rng.randint(60, 300))
        expiry = REFERENCE_DATE + timedelta(days=rng.randint(31, 365))
        rows.append([
            f"SYN-{number:03d}", f"{property_number:04d}",
            f"{property_number} Fictional Lantern Terrace, Imaginary Borough",
            CERTIFICATE_TYPES[(number - 1) % len(CERTIFICATE_TYPES)], f"FICTIONAL-CERT-{number:04d}",
            issue.strftime(FORMATS[(number - 1) % 4]),
            expiry.strftime(FORMATS[number % 4]), "REVIEWED",
        ])

    rows[0][1:4] = [" 0001 ", "  1 Fictional   Lantern Terrace, Imaginary Borough ", " Gas Safety Certificate "]
    rows[1][3] = " electrical installation condition report "
    rows[2][1] = ""
    rows[3][2] = " "
    rows[4][4] = ""
    rows[5][6] = ""
    rows[6][5] = "31/02/2026"
    rows[7][5] = "2026-12-03"
    rows[8][5:7] = ["2026-11-02", "2026-11-01"]
    rows[9][6] = "2026-12-01"
    rows[10][6] = "2027-01-01"
    rows[11][3] = "Safety"
    rows[12][7] = "Done"
    rows[13][7] = " pending "
    rows[14][7] = " Action Required "
    rows[16] = rows[15].copy()
    rows[18][0] = rows[17][0]
    rows[21][3:5] = rows[20][3:5]
    rows[22].append("unexpected column")
    rows[23].pop()

    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\r\n", quoting=csv.QUOTE_ALL)
        writer.writerow(FIELDS)
        writer.writerows(rows[:24])
        writer.writerow([])
        writer.writerow([" "] * len(FIELDS))
        writer.writerows(rows[24:])


if __name__ == "__main__":
    generate_sample(Path(__file__).resolve().parent / "data" / "sample_records.csv")
