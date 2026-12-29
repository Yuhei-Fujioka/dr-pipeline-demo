"""Stage 1: build the pre-training dataset from MIMIC-IV tables."""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import asdict, dataclass
from pathlib import Path

from ..errors import PipelineError
from .atc import NdcAtcResolver, RxNavClient
from .dataset import save_records, split_records
from .icd import DiagnosisMapper, IcdHierarchy, load_gem_icd9_to_icd10
from .mimic import load_tables
from .monthly import PatientRecord, WindowConfig, build_records
from .vocab import Vocab


@dataclass
class DatasetConfig:
    mimic_dir: str
    gem_path: str  # CMS ICD-9 -> ICD-10-CM GEM, `*_I9gem.txt`
    tabular_path: str  # CMS ICD-10-CM tabular XML
    out_dir: str  # patient-level output, e.g. data/processed/mimic-iv-demo
    report_dir: str  # aggregate-only summary.json, e.g. reports/mimic-iv-demo
    atc_cache: str = "data/interim/rxnav/ndc_atc.json"
    offline: bool = False  # use the ATC cache only, no RxNav requests
    window_months: int = 12
    max_diagnoses: int = 50
    max_prescriptions: int = 30
    min_count: int = 1
    val_fraction: float = 0.1
    test_fraction: float = 0.1
    seed: int = 0


def _describe(values: list[float]) -> dict[str, float]:
    if not values:
        return {}
    s = sorted(values)
    return {
        "mean": round(sum(s) / len(s), 2),
        "p50": s[len(s) // 2],
        "p95": s[min(len(s) - 1, int(0.95 * len(s)))],
        "max": s[-1],
    }


def _token_counts(records: list[PatientRecord], kind: str) -> Counter[str]:
    counts: Counter[str] = Counter()
    for r in records:
        for m in r.months:
            for token in getattr(m, kind):
                counts.update(token)
    return counts


def _months_with_both(records: list[PatientRecord]) -> dict:
    """How many months hold both a diagnosis and a prescription token. The paper's cross-reference
    block attends between the diagnoses and the treatments of one month, so only such months
    give it both sides."""
    both = [sum(1 for m in r.months if m.diagnoses and m.prescriptions) for r in records]
    n_months = sum(len(r.months) for r in records)
    return {
        "per_patient": _describe(both),
        "patients_without_any": sum(1 for b in both if b == 0),
        "months": sum(both),
        "months_with_claims": n_months,
    }


def build_pretrain_dataset(cfg: DatasetConfig) -> dict:
    """Write `{train,val,test}.jsonl.gz`, `vocab_diagnosis.json` and `vocab_prescription.json`
    to `out_dir`, and `summary.json` to `report_dir`.

    Vocabularies hold sub-tokens and are built from the training split only. `summary.json`
    has aggregate statistics only (no patient-level rows)."""
    mapper = DiagnosisMapper(
        IcdHierarchy.from_tabular_xml(cfg.tabular_path), load_gem_icd9_to_icd10(cfg.gem_path)
    )
    resolver = NdcAtcResolver(RxNavClient(), cfg.atc_cache, cfg.offline)
    window = WindowConfig(cfg.window_months, cfg.max_diagnoses, cfg.max_prescriptions)
    try:
        month_stats: Counter[str] = Counter()
        records, attrition = build_records(
            load_tables(cfg.mimic_dir), mapper, resolver, window, month_stats
        )
    finally:
        resolver.save()
    if not records:
        raise PipelineError(f"no patient records were built; attrition: {dict(attrition)}")

    train, val, test = split_records(records, cfg.val_fraction, cfg.test_fraction, cfg.seed)
    out = Path(cfg.out_dir)
    out.mkdir(parents=True, exist_ok=True)
    for name, split in (("train", train), ("val", val), ("test", test)):
        save_records(out / f"{name}.jsonl.gz", split)

    vocab_sizes = {}
    for kind, filename in (
        ("diagnoses", "vocab_diagnosis.json"),
        ("prescriptions", "vocab_prescription.json"),
    ):
        vocab = Vocab.from_counts(_token_counts(train, kind), cfg.min_count)
        vocab.save(out / filename)
        vocab_sizes[kind] = len(vocab)

    summary = {
        "config": asdict(cfg),
        "attrition": dict(attrition),
        "n_patients": {"train": len(train), "val": len(val), "test": len(test)},
        "sex": dict(Counter(r.sex for r in records)),
        "age": _describe([r.age for r in records]),
        "months_with_claims_per_patient": _describe([len(r.months) for r in records]),
        "unique_tokens_per_patient": _describe(
            [
                len(
                    {t for m in r.months for t in m.diagnoses}
                    | {t for m in r.months for t in m.prescriptions}
                )
                for r in records
            ]
        ),
        "months_with_diagnosis_and_prescription": _months_with_both(records),
        "months_with_one_kind_only": dict(month_stats),
        "vocab_size_with_special_tokens": vocab_sizes,
        "diagnosis_mapping_per_distinct_code": dict(mapper.stats),
        "icd9_one_to_many_depth_after_collapse": {
            str(k): v for k, v in sorted(mapper.collapsed_depth.items())
        },
        "ndc_mapping_per_ndc_lookup": dict(resolver.stats),
    }
    report = Path(cfg.report_dir)
    report.mkdir(parents=True, exist_ok=True)
    (report / "summary.json").write_text(json.dumps(summary, indent=2))
    return summary
