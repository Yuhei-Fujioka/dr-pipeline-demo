"""Build the paper's input: per patient, a 12-month window of monthly claims.

MIMIC-IV has no monthly claims, so events are placed in the calendar month of the admission
(diagnoses) or of the prescription start. An admission's diagnoses are also placed in every
other month where a prescription of that admission starts, as a monthly claim of a stay lists
its diagnoses each month. The paper's cross-reference block attends between the diagnoses and
the treatments of one month, so only months holding both are kept. Each month holds
de-duplicated diagnosis tokens and prescription tokens (five hierarchical sub-tokens each). The
sex token and age come from `patients`. Procedures are not used.
"""

from __future__ import annotations

from collections import Counter
from dataclasses import dataclass, field

import pandas as pd

from ..errors import PipelineError
from .atc import NdcAtcResolver, normalize_ndc
from .icd import DiagnosisMapper, Token


@dataclass
class Month:
    offset: int  # 0-11: months since the start of the window
    diagnoses: list[Token]
    prescriptions: list[Token]


@dataclass
class PatientRecord:
    subject_id: int
    sex: str  # "M" or "F"
    age: float  # years at the end of the window
    months: list[Month] = field(default_factory=list)  # only months with claims, in order


@dataclass
class WindowConfig:
    window_months: int = 12
    max_diagnoses: int = 50  # per month; the paper truncates to 50
    max_prescriptions: int = 30  # per month; the paper truncates to 30


def _parse_times(table: pd.DataFrame, name: str, column: str) -> pd.Series:
    """The column as timestamps; missing values stay missing. Values in another format stop the
    build with their number, not the values, which are patient data."""
    times = pd.to_datetime(table[column], format="%Y-%m-%d %H:%M:%S", errors="coerce")
    unreadable = int((times.isna() & table[column].notna()).sum())
    if unreadable:
        raise PipelineError(
            f"{name}.{column}: {unreadable} of {len(table)} values are not YYYY-MM-DD HH:MM:SS"
        )
    return times


def _month_index(ts: pd.Series) -> pd.Series:
    return ts.dt.year * 12 + ts.dt.month - 1


def _diagnosis_events(tables: dict[str, pd.DataFrame], mapper: DiagnosisMapper) -> pd.DataFrame:
    adm = tables["admissions"].copy()
    adm["admittime"] = _parse_times(adm, "admissions", "admittime")
    dx = tables["diagnoses_icd"].dropna(subset=["hadm_id", "icd_code", "icd_version"])
    dx = dx.merge(adm[["hadm_id", "admittime"]], on="hadm_id", how="inner")
    pairs = dx[["icd_code", "icd_version"]].drop_duplicates()
    lookup = {
        (c, int(v)): mapper(c, int(v))
        for c, v in zip(pairs["icd_code"], pairs["icd_version"], strict=True)
    }
    dx["token"] = [
        lookup[(c, int(v))] for c, v in zip(dx["icd_code"], dx["icd_version"], strict=True)
    ]
    dx = dx[dx["token"].notna()].copy()
    dx["month"] = _month_index(dx["admittime"])
    return dx.sort_values(["subject_id", "admittime", "hadm_id", "seq_num"])[
        ["subject_id", "month", "token", "hadm_id"]
    ]


def _prescription_events(tables: dict[str, pd.DataFrame], resolver: NdcAtcResolver) -> pd.DataFrame:
    adm = tables["admissions"].copy()
    adm["admittime"] = _parse_times(adm, "admissions", "admittime")
    rx = tables["prescriptions"]
    rx = rx.assign(time=_parse_times(rx, "prescriptions", "starttime"))
    rx = rx.merge(adm[["hadm_id", "admittime"]], on="hadm_id", how="left")
    rx["time"] = rx["time"].fillna(rx["admittime"])
    rx["ndc11"] = [normalize_ndc(n) for n in rx["ndc"]]
    rx = rx.dropna(subset=["time", "ndc11"])
    resolver.prefetch(rx["ndc11"].unique())
    tokens = {n: resolver.resolve(n) for n in rx["ndc11"].unique()}
    rx = rx.assign(token_list=rx["ndc11"].map(tokens)).explode("token_list")
    rx = rx[rx["token_list"].notna()].rename(columns={"token_list": "token"})
    rx["month"] = _month_index(rx["time"])
    return rx.sort_values(["subject_id", "time"])[["subject_id", "month", "token", "hadm_id"]]


def _spread_diagnoses_over_stay(dx: pd.DataFrame, rx: pd.DataFrame) -> pd.DataFrame:
    """Add a copy of each admission's diagnoses to every other month where a prescription of
    that admission starts. Within a month, diagnoses keep their order (admission time, then
    sequence number)."""
    dx = dx.reset_index(drop=True).assign(order=lambda d: range(len(d)))
    rx_months = rx.dropna(subset=["hadm_id"])[["subject_id", "hadm_id", "month"]]
    rx_months = rx_months.astype({"hadm_id": "int64"}).drop_duplicates()
    copies = dx.merge(rx_months, on=["subject_id", "hadm_id"], suffixes=("_dx", ""))
    copies = copies[copies["month"] != copies["month_dx"]].drop(columns="month_dx")
    out = pd.concat([dx, copies[dx.columns]], ignore_index=True)
    return out.sort_values(["subject_id", "month", "order"], kind="stable").drop(columns="order")


def _dedupe_truncate(tokens: list[Token], limit: int) -> list[Token]:
    return list(dict.fromkeys(tokens))[:limit]


def _count_single_kind_months(
    adm_months: dict[int, dict[str, list[int | None]]], start: int, end: int, stats: Counter[str]
) -> None:
    for month, kinds in adm_months.items():
        if not start <= month <= end:
            continue
        stats["rx_events_in_window"] += len(kinds["rx"])
        stats["rx_events_without_admission_id"] += sum(1 for h in kinds["rx"] if h is None)
        if kinds["dx"] and kinds["rx"]:
            continue
        kind, other = ("dx", "rx") if kinds["dx"] else ("rx", "dx")
        stats[f"months_{kind}_only"] += 1
        here = {h for h in kinds[kind] if h is not None}
        elsewhere = {
            h for m, v in adm_months.items() if m != month for h in v[other] if h is not None
        }
        # A prescription-only month cannot have its admission's diagnoses elsewhere: they would
        # have been copied into it (`_spread_diagnoses_over_stay`). Only diagnosis-only months
        # are counted.
        if kind == "dx" and here & elsewhere:
            stats["months_dx_only_with_same_admission_rx_in_another_month"] += 1


def build_records(
    tables: dict[str, pd.DataFrame],
    diagnosis_mapper: DiagnosisMapper,
    ndc_resolver: NdcAtcResolver,
    cfg: WindowConfig | None = None,
    month_stats: Counter[str] | None = None,
) -> tuple[list[PatientRecord], Counter[str]]:
    """One record per patient. Only months holding both a mapped diagnosis and a mapped
    prescription are used (the paper's cross-reference needs both in a month; procedures are
    not used). The window is the `window_months` calendar months starting at the patient's
    first such month, so its first month (offset 0) is always kept. Patients are kept only if
    they have such a month and sex and age are known. Returns the records and attrition counts.

    If `month_stats` is given, it is filled with counts over the windows of the included
    patients, before months holding one kind only are left out: months holding only diagnoses or
    only prescriptions, how many of those have the other kind of record of the same admission
    (`hadm_id`) in another month, and prescription token events without an admission id."""
    cfg = cfg or WindowConfig()
    rx = _prescription_events(tables, ndc_resolver)
    dx = _spread_diagnoses_over_stay(_diagnosis_events(tables, diagnosis_mapper), rx)
    patients = tables["patients"].set_index("subject_id")

    by_patient: dict[int, dict[int, dict[str, list[Token]]]] = {}
    # admission ids of the events in each patient's month; None when the event has none
    admissions: dict[int, dict[int, dict[str, list[int | None]]]] = {}
    for kind, events in (("dx", dx), ("rx", rx)):
        for subject_id, month, token, hadm_id in zip(
            events["subject_id"], events["month"], events["token"], events["hadm_id"], strict=True
        ):
            months = by_patient.setdefault(int(subject_id), {})
            months.setdefault(int(month), {"dx": [], "rx": []})[kind].append(token)
            adm_months = admissions.setdefault(int(subject_id), {})
            adm_months.setdefault(int(month), {"dx": [], "rx": []})[kind].append(
                None if pd.isna(hadm_id) else int(hadm_id)
            )

    attrition: Counter[str] = Counter()
    records: list[PatientRecord] = []
    for subject_id, months in sorted(by_patient.items()):
        attrition["patients_with_events"] += 1
        if not any(v["dx"] for v in months.values()):
            attrition["excluded_no_diagnosis"] += 1
            continue
        if not any(v["rx"] for v in months.values()):
            attrition["excluded_no_prescription"] += 1
            continue
        both = {m: v for m, v in months.items() if v["dx"] and v["rx"]}
        if not both:
            attrition["excluded_no_month_with_diagnosis_and_prescription"] += 1
            continue
        start = min(both)
        end = start + cfg.window_months - 1
        kept = {m: v for m, v in both.items() if m <= end}
        if subject_id not in patients.index:
            attrition["excluded_no_patient_row"] += 1
            continue
        row = patients.loc[subject_id]
        if row["gender"] not in ("M", "F") or pd.isna(row["anchor_age"]):
            attrition["excluded_no_sex_or_age"] += 1
            continue
        if month_stats is not None:
            _count_single_kind_months(admissions[subject_id], start, end, month_stats)
        end_year = end // 12
        age = float(row["anchor_age"]) + (end_year - int(row["anchor_year"]))
        records.append(
            PatientRecord(
                subject_id=subject_id,
                sex=row["gender"],
                age=age,
                months=[
                    Month(
                        offset=m - start,
                        diagnoses=_dedupe_truncate(v["dx"], cfg.max_diagnoses),
                        prescriptions=_dedupe_truncate(v["rx"], cfg.max_prescriptions),
                    )
                    for m, v in sorted(kept.items())
                ],
            )
        )
    attrition["patients_included"] = len(records)
    return records, attrition
