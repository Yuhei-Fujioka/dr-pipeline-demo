"""Locate and read the MIMIC-IV hosp tables."""

from __future__ import annotations

from pathlib import Path

import pandas as pd

from .schema import STRING_COLUMNS, TABLE_COLUMNS


def find_table(mimic_dir: str | Path, name: str) -> Path:
    root = Path(mimic_dir)
    for base in (root / "hosp", root):
        for suffix in (".csv.gz", ".csv"):
            candidate = base / f"{name}{suffix}"
            if candidate.exists():
                return candidate
    raise FileNotFoundError(f"table '{name}' not found under {root} (looked in hosp/ and ./)")


def load_tables(mimic_dir: str | Path) -> dict[str, pd.DataFrame]:
    """Read only the columns the pipeline needs. Code columns are read as text."""
    tables = {}
    for name, cols in TABLE_COLUMNS.items():
        dtype = {c: t for c, t in STRING_COLUMNS.items() if c in cols}
        tables[name] = pd.read_csv(
            find_table(mimic_dir, name), usecols=cols, dtype=dtype, low_memory=False
        )
    return tables
