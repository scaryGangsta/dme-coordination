"""Intake-time inputs shared by both engines: the supplier directory + the Medicare cost basis.
Lives in `core` so neither engine has to import from the other."""
import csv
import os

PART_B_DEDUCTIBLE_2026 = 283.0       # annual Part B deductible (paid first)
MONTHLY_RENTAL_ALLOWABLE = 45.0      # mock allowed monthly rental for a K0001
RENTAL_MONTHS = 13                   # capped-rental period → ownership transfers

# repo root = .../dme-coordination ; this file is .../dme/core/intake.py → up 3
_DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.dirname(__file__))),
                     "data", "sample-supplier-directory.csv")


def _load_directory() -> list[dict]:
    with open(_DATA, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))
