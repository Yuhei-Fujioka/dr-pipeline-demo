from collections import Counter

import pandas as pd
import pytest
from helpers import GEM_TEXT, TABULAR_XML, FakeRxNav, mini_tables

from drugrepo.data.atc import NdcAtcResolver
from drugrepo.data.icd import DiagnosisMapper, IcdHierarchy, load_gem_icd9_to_icd10
from drugrepo.data.monthly import WindowConfig, build_records
from drugrepo.data.vocab import PAD

E11 = ("CH04", "E10-E14", "E11", "E119", PAD)
I10 = ("CH09", "I10-I16", "I10", PAD, PAD)
# atorvastatin has a single-agent class and a combination-product class; both are kept
ATORVA = ("C", "C10", "C10A", "C10AA", PAD)
ATORVA_COMBO = ("C", "C10", "C10B", "C10BA", PAD)
METFORMIN = ("A", "A10", "A10B", "A10BA", PAD)


@pytest.fixture
def mappers(tmp_path):
    (tmp_path / "t.xml").write_text(TABULAR_XML)
    (tmp_path / "g.txt").write_text(GEM_TEXT)
    mapper = DiagnosisMapper(
        IcdHierarchy.from_tabular_xml(tmp_path / "t.xml"),
        load_gem_icd9_to_icd10(tmp_path / "g.txt"),
    )
    return mapper, NdcAtcResolver(FakeRxNav())


def test_monthly_windows_dedupe_and_inclusion(mappers):
    records, attrition = build_records(mini_tables(), *mappers)
    assert [r.subject_id for r in records] == [1, 3]
    assert dict(attrition) == {
        "patients_with_events": 3,
        "excluded_no_prescription": 1,
        "patients_included": 2,
    }

    p1 = records[0]
    assert (p1.sex, p1.age) == ("M", 60.0)
    assert [m.offset for m in p1.months] == [
        0,
        2,
    ]  # January and March; months without claims are skipped
    # ICD-9 25000 -> E119, I10, then ICD-9 4019 -> I10 again (de-duplicated)
    assert p1.months[0].diagnoses == [E11, I10]
    assert p1.months[0].prescriptions == [ATORVA, ATORVA_COMBO, METFORMIN]
    assert p1.months[1].diagnoses == [I10]
    assert p1.months[1].prescriptions == [ATORVA, ATORVA_COMBO]  # NDC given as "71015523.0"

    # patient 3's second admission is 14 months after the first, outside the 12-month window
    p3 = records[1]
    assert [m.offset for m in p3.months] == [0]
    assert p3.age == 40.0


def test_window_length_changes_what_is_included(mappers):
    records, _ = build_records(mini_tables(), *mappers, WindowConfig(window_months=24))
    p3 = next(r for r in records if r.subject_id == 3)
    assert [m.offset for m in p3.months] == [0, 14]
    assert p3.age == 41.0  # age is taken at the end of the window


def test_per_month_truncation(mappers):
    records, _ = build_records(
        mini_tables(), *mappers, WindowConfig(max_diagnoses=1, max_prescriptions=1)
    )
    first_month = records[0].months[0]
    assert first_month.diagnoses == [E11]
    assert first_month.prescriptions == [ATORVA]


def _with_rows(tables, name, rows):
    tables[name] = pd.concat([tables[name], pd.DataFrame(rows)], ignore_index=True)


def test_stay_diagnoses_follow_its_prescriptions_and_one_kind_months_are_left_out(mappers):
    tables = mini_tables()
    # patient 1: admission 11 (Mar 20) has one more prescription starting in April, and one
    # prescription without an admission id starts in May. Admission 12 (Feb) has a diagnosis
    # but no prescription. Patient 4: a diagnosis in January and only a prescription without an
    # admission id in February, so no month holds both.
    _with_rows(
        tables,
        "patients",
        {"subject_id": [4], "gender": ["F"], "anchor_age": [50], "anchor_year": [2150]},
    )
    _with_rows(
        tables,
        "admissions",
        {
            "subject_id": [1, 4],
            "hadm_id": [12, 40],
            "admittime": ["2150-02-10 08:00:00", "2150-01-10 08:00:00"],
        },
    )
    _with_rows(
        tables,
        "diagnoses_icd",
        {
            "subject_id": [1, 4],
            "hadm_id": [12, 40],
            "seq_num": [1, 1],
            "icd_code": ["25000", "I10"],
            "icd_version": [9, 10],
        },
    )
    _with_rows(
        tables,
        "prescriptions",
        {
            "subject_id": [1, 1, 4],
            "hadm_id": [11, None, None],
            "starttime": ["2150-04-02 12:00:00", "2150-05-01 12:00:00", "2150-02-01 12:00:00"],
            "ndc": ["93717510", "93717510", "93717510"],
        },
    )
    stats: Counter[str] = Counter()
    records, attrition = build_records(tables, *mappers, month_stats=stats)

    assert [r.subject_id for r in records] == [1, 3]
    assert attrition["excluded_no_month_with_diagnosis_and_prescription"] == 1  # patient 4
    p1 = records[0]
    # February (diagnosis only) and May (prescription only) are left out; April gets
    # admission 11's diagnosis
    assert [m.offset for m in p1.months] == [0, 2, 3]
    assert p1.months[2].diagnoses == [I10]
    assert p1.months[2].prescriptions == [METFORMIN]
    # counted before one-kind months are left out; May has no admission id, so no diagnosis
    # is brought into it
    assert stats["months_dx_only"] == 1  # February
    assert stats["months_rx_only"] == 1  # May
    assert stats["months_dx_only_with_same_admission_rx_in_another_month"] == 0  # adm. 12
    assert stats["rx_events_without_admission_id"] == 1


def test_window_starts_at_the_first_month_holding_both(mappers):
    tables = mini_tables()
    # patient 5: January has a diagnosis only (admission 50, no prescription); March and the
    # next February hold both. Counted from January, the next February would be 13 months on.
    _with_rows(
        tables,
        "patients",
        {"subject_id": [5], "gender": ["M"], "anchor_age": [30], "anchor_year": [2150]},
    )
    _with_rows(
        tables,
        "admissions",
        {
            "subject_id": [5, 5, 5],
            "hadm_id": [50, 51, 52],
            "admittime": ["2150-01-10 08:00:00", "2150-03-10 08:00:00", "2151-02-10 08:00:00"],
        },
    )
    _with_rows(
        tables,
        "diagnoses_icd",
        {
            "subject_id": [5, 5, 5],
            "hadm_id": [50, 51, 52],
            "seq_num": [1, 1, 1],
            "icd_code": ["25000", "I10", "I10"],
            "icd_version": [9, 10, 10],
        },
    )
    _with_rows(
        tables,
        "prescriptions",
        {
            "subject_id": [5, 5],
            "hadm_id": [51, 52],
            "starttime": ["2150-03-10 12:00:00", "2151-02-10 12:00:00"],
            "ndc": ["93717510", "93717510"],
        },
    )
    records, _ = build_records(tables, *mappers)
    p5 = next(r for r in records if r.subject_id == 5)
    assert [m.offset for m in p5.months] == [0, 11]  # March, then the next February
    assert all(m.diagnoses and m.prescriptions for m in p5.months)
    assert p5.age == 31.0  # the window ends in February 2151
