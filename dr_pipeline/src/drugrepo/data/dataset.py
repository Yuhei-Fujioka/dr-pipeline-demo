"""Model-agnostic storage of patient records and the patient-level split.

Turning records into model inputs (sub-token ids, partial masking, batching) belongs to the
pre-training code, which runs in a separate environment and is not part of this repository.
"""

from __future__ import annotations

import gzip
import json
from dataclasses import asdict
from pathlib import Path

import numpy as np

from .monthly import Month, PatientRecord


def save_records(path: str | Path, records: list[PatientRecord]) -> None:
    with gzip.open(path, "wt", encoding="utf-8") as f:
        for r in records:
            f.write(json.dumps(asdict(r), ensure_ascii=False) + "\n")


def load_records(path: str | Path) -> list[PatientRecord]:
    records = []
    with gzip.open(path, "rt", encoding="utf-8") as f:
        for line in f:
            d = json.loads(line)
            months = [
                Month(
                    m["offset"],
                    [tuple(t) for t in m["diagnoses"]],
                    [tuple(t) for t in m["prescriptions"]],
                )
                for m in d["months"]
            ]
            records.append(PatientRecord(d["subject_id"], d["sex"], d["age"], months))
    return records


def split_records(
    records: list[PatientRecord], val_fraction: float, test_fraction: float, seed: int
) -> tuple[list[PatientRecord], list[PatientRecord], list[PatientRecord]]:
    """Random split by patient (the paper uses 8:1:1), so no patient is in two sets."""
    order = np.random.default_rng(seed).permutation(len(records))
    n_val = int(round(len(records) * val_fraction))
    n_test = int(round(len(records) * test_fraction))
    val_idx = set(order[:n_val].tolist())
    test_idx = set(order[n_val : n_val + n_test].tolist())
    train = [r for i, r in enumerate(records) if i not in val_idx | test_idx]
    val = [r for i, r in enumerate(records) if i in val_idx]
    test = [r for i, r in enumerate(records) if i in test_idx]
    return train, val, test
