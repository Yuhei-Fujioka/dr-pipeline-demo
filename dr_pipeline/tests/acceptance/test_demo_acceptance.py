"""Acceptance tests: the criteria in docs/acceptance-criteria.json, checked on dummy data.

The tests never read real data, not even the public MIMIC-IV demo: the fixture `built` writes
small dummy inputs in the real file formats (see `write_dummy_inputs`) and runs the pipeline on
them. The dummy data is built to contain the cases the criteria are about (codes that map, are
cut short or are dropped; months outside the window; months over the limits; patients who are
excluded, for each reason), so the tests check those cases instead of depending on what a real
dataset happens to contain.

These tests define what "the dataset is correct" means, so they are protected from edits by the
agent (see `.claude/settings.json`).
"""

from __future__ import annotations

import gzip
import json
from pathlib import Path

import pandas as pd
import pytest

from drugrepo.data.atc import NdcAtcResolver
from drugrepo.data.dataset import load_records
from drugrepo.data.pipeline import DatasetConfig, build_pretrain_dataset

WINDOW, MAX_DX, MAX_RX = 12, 50, 30

# --- dummy reference tables -----------------------------------------------------------------

# ICD-10-CM chapters and blocks, in the layout of the CMS tabular XML. Z99 is in no block, so
# codes in it have an unknown category.
TABULAR = """<?xml version="1.0" encoding="UTF-8"?>
<ICD10CM.tabular>
<chapter><name>4</name><desc>Endocrine (E00-E89)</desc>
<sectionIndex><sectionRef first="E08" last="E13" id="E08-E13">Diabetes</sectionRef>
</sectionIndex>
</chapter>
<chapter><name>9</name><desc>Circulatory (I00-I99)</desc>
<sectionIndex><sectionRef first="I10" last="I16" id="I10-I16">Hypertension</sectionRef>
</sectionIndex>
</chapter>
<chapter><name>14</name><desc>Genitourinary (N00-N99)</desc>
<sectionIndex><sectionRef first="N17" last="N19" id="N17-N19">Renal failure</sectionRef>
</sectionIndex>
</chapter>
</ICD10CM.tabular>
"""

# ICD-9 code -> ICD-10-CM candidates, one case per outcome of the conversion.
GEM = {
    "4019": ["I10"],  # one to one, 3 characters
    "25000": ["E119"],  # one to one, 4 characters
    "25060": ["E1140", "E1142"],  # one to many, agree down to level 4
    "25002": ["E1165", "E1100"],  # one to many, agree down to level 3
    "5868": ["N170", "N189"],  # one to many, disagree at level 3 (same block): dropped
    "2503": ["I10", "N189"],  # one to many, disagree at the chapter: dropped
    "7999": ["Z999"],  # candidate with an unknown category: dropped
    "36570": [],  # no ICD-10 equivalent (NoDx): dropped
}
ICD9_KEPT = ["4019", "25000", "25060", "25002"]
ICD9_DROPPED = ["5868", "2503", "7999", "36570", "99999"]  # 99999 is not in the GEM
ICD10_KEPT = ["I10", "E119", "E11649", "N189"]  # E11649 has 6 characters: cut to 5
ICD10_DROPPED = ["Z9989"]  # unknown category

# NDC -> ingredients -> ATC classes, as RxNav answers them. One case per outcome of the lookup.
NDC_INGREDIENTS = {
    "00000000001": [("1001", "statin")],  # two classes, one for combination products
    "00000000002": [("1002", "biguanide")],
    "00000000003": [("1003", "anilide")],  # one level-4 class and one class of another level
    "00000000004": [],  # no RxNorm ingredient
    "00000000005": [("1005", "unclassified")],  # ingredient without an ATC class
    "00000000007": [("1001", "statin"), ("1002", "biguanide")],  # combination product
}
INGREDIENT_ATC = {
    "1001": [("C10AA", "HMG CoA reductase inhibitors"), ("C10BA", "Lipid combinations")],
    "1002": [("A10BA", "Biguanides")],
    "1003": [("N02BE", "Anilides"), ("N02", "Analgesics")],
    "1005": [],
}
NDC_MAPPED = ["00000000001", "00000000002", "00000000003", "00000000007"]
NDC_UNMAPPED = ["00000000004", "00000000005", "00000000006"]  # ...6 is not in the cache

# Many distinct codes for the patient whose month goes over the limits.
MANY_DX = [f"E11{i:02d}" for i in range(MAX_DX + 10)]
MANY_ATC = [f"{a}{b:02d}{c}A" for a in "ABC" for b in (1, 2) for c in "ABCDEFG"][: MAX_RX + 10]
MANY_NDC = [f"0000000{i:04d}" for i in range(100, 100 + len(MANY_ATC))]
for ndc, atc in zip(MANY_NDC, MANY_ATC, strict=True):
    NDC_INGREDIENTS[ndc] = [(f"2{ndc[-4:]}", "many")]
    INGREDIENT_ATC[f"2{ndc[-4:]}"] = [(atc, "many")]

# Patient ids have 8 digits like MIMIC-IV's, so that they cannot turn up in the summary by chance.
REGULAR = [91000001 + i for i in range(20)]
LONG, BUSY = 91000101, 91000102  # an event 14 months after the first; a month over the limits
# months holding only a diagnosis or only a prescription, before and inside the window
ONE_KIND = 91000103
NO_RX, NO_DX, RX_TOO_LATE = 91000201, 91000202, 91000203
NO_SEX, NO_AGE, NO_PATIENT_ROW, ONLY_DROPPED_DX = 91000204, 91000205, 91000206, 91000207
EXPECTED_EXCLUSIONS = {
    "excluded_no_prescription": 1,  # NO_RX
    "excluded_no_diagnosis": 2,  # NO_DX, ONLY_DROPPED_DX
    # RX_TOO_LATE: a diagnosis and, 14 months later, a prescription, never in the same month
    "excluded_no_month_with_diagnosis_and_prescription": 1,
    "excluded_no_sex_or_age": 2,  # NO_SEX, NO_AGE
    "excluded_no_patient_row": 1,  # NO_PATIENT_ROW
}
EXPECTED_INCLUDED = len(REGULAR) + 3  # REGULAR, LONG, BUSY, ONE_KIND


class DummyRxNav:
    """Answers like RxNav's, from the tables above; used once to write the cache."""

    def ndc_to_ingredients(self, ndc11: str) -> list[tuple[str, str]]:
        return NDC_INGREDIENTS.get(ndc11, [])

    def ingredient_atc(self, rxcui: str) -> list[tuple[str, str]]:
        return INGREDIENT_ATC.get(rxcui, [])


def dummy_tables() -> dict[str, pd.DataFrame]:
    """MIMIC-IV hosp tables (only the columns the pipeline reads) for the patients above."""
    patients, admissions, diagnoses, prescriptions = [], [], [], []
    next_hadm = iter(range(5000, 6000))

    def admit(subject: int, when: str, icd: list[tuple[str, int]], ndcs: list[str]) -> int:
        hadm = next(next_hadm)
        admissions.append((subject, hadm, when))
        for seq, (code, version) in enumerate(icd, start=1):
            diagnoses.append((subject, hadm, seq, code, version))
        for ndc in ndcs:
            prescriptions.append((subject, hadm, when, ndc))
        return hadm

    every_dx = [(c, 9) for c in ICD9_KEPT + ICD9_DROPPED] + [
        (c, 10) for c in ICD10_KEPT + ICD10_DROPPED
    ]
    for i, subject in enumerate(REGULAR):
        patients.append((subject, "MF"[i % 2], 30 + i, 2150))
        month = 1 + i % 12
        admit(subject, f"2150-{month:02d}-05 10:00:00", every_dx, NDC_MAPPED + NDC_UNMAPPED)
        later = f"{2150 + (month + 2 > 12)}-{(month + 2 - 1) % 12 + 1:02d}-10 09:00:00"
        admit(subject, later, [("I10", 10), ("I10", 10)], ["00000000002", "00000000002"])

    patients.append((LONG, "F", 50, 2150))
    admit(LONG, "2150-01-05 10:00:00", [("E119", 10)], ["00000000001"])
    admit(LONG, "2150-12-20 10:00:00", [("N189", 10)], ["00000000002"])  # month 11: inside
    admit(LONG, "2151-03-10 08:00:00", [("I10", 10)], ["00000000003"])  # month 14: outside

    patients.append((ONE_KIND, "M", 45, 2150))
    admit(ONE_KIND, "2150-01-10 10:00:00", [("E119", 10)], [])  # diagnosis only, before
    stay = admit(ONE_KIND, "2150-03-25 10:00:00", [("I10", 10)], ["00000000001"])
    # the stay goes on into April, where a prescription starts: April has no diagnosis of its own
    prescriptions.append((ONE_KIND, stay, "2150-04-02 09:00:00", "00000000002"))
    admit(ONE_KIND, "2150-09-10 10:00:00", [("N189", 10)], [])  # diagnosis only, inside
    admit(ONE_KIND, "2150-11-10 10:00:00", [], ["00000000003"])  # prescription only, inside
    # 11 months after March (inside), but 13 months after the first diagnosis in January
    admit(ONE_KIND, "2151-02-10 10:00:00", [("I10", 10)], ["00000000001"])

    patients.append((BUSY, "M", 60, 2150))
    admit(BUSY, "2150-06-01 10:00:00", [(c, 10) for c in MANY_DX], MANY_NDC)

    patients.append((NO_RX, "F", 40, 2150))
    admit(NO_RX, "2150-02-01 10:00:00", [("I10", 10)], [])
    patients.append((NO_DX, "M", 40, 2150))
    admit(NO_DX, "2150-02-01 10:00:00", [], ["00000000001"])
    patients.append((RX_TOO_LATE, "F", 40, 2150))
    admit(RX_TOO_LATE, "2150-02-01 10:00:00", [("I10", 10)], [])
    admit(RX_TOO_LATE, "2151-04-01 10:00:00", [], ["00000000001"])
    patients.append((NO_SEX, None, 40, 2150))
    admit(NO_SEX, "2150-02-01 10:00:00", [("I10", 10)], ["00000000001"])
    patients.append((NO_AGE, "M", None, 2150))
    admit(NO_AGE, "2150-02-01 10:00:00", [("I10", 10)], ["00000000001"])
    admit(NO_PATIENT_ROW, "2150-02-01 10:00:00", [("I10", 10)], ["00000000001"])
    patients.append((ONLY_DROPPED_DX, "F", 40, 2150))
    admit(ONLY_DROPPED_DX, "2150-02-01 10:00:00", [("5868", 9), ("Z9989", 10)], ["00000000001"])

    return {
        "patients": pd.DataFrame(
            patients, columns=["subject_id", "gender", "anchor_age", "anchor_year"]
        ),
        "admissions": pd.DataFrame(admissions, columns=["subject_id", "hadm_id", "admittime"]),
        "diagnoses_icd": pd.DataFrame(
            diagnoses, columns=["subject_id", "hadm_id", "seq_num", "icd_code", "icd_version"]
        ),
        "prescriptions": pd.DataFrame(
            prescriptions, columns=["subject_id", "hadm_id", "starttime", "ndc"]
        ),
    }


def write_dummy_inputs(base: Path) -> dict[str, Path]:
    """Write the dummy inputs in the real formats; return their paths."""
    paths = {
        "mimic": base / "mimic",
        "gem": base / "2018_I9gem.txt",
        "tabular": base / "icd10cm_tabular.xml",
        "cache": base / "ndc_atc.json",
    }
    hosp = paths["mimic"] / "hosp"
    hosp.mkdir(parents=True)
    for name, df in dummy_tables().items():
        with gzip.open(hosp / f"{name}.csv.gz", "wt") as f:
            df.to_csv(f, index=False)
    paths["tabular"].write_text(TABULAR)
    gem_lines = [f"{i9:<5} {i10:<7} 10000" for i9, targets in GEM.items() for i10 in targets]
    gem_lines += [f"{i9:<5} NoDx    11000" for i9, targets in GEM.items() if not targets]
    paths["gem"].write_text("\r\n".join(gem_lines) + "\r\n")  # CRLF like the CMS file
    resolver = NdcAtcResolver(DummyRxNav(), paths["cache"])
    resolver.prefetch(NDC_INGREDIENTS)
    resolver.save()
    return paths


@pytest.fixture(scope="module")
def built(tmp_path_factory):
    base = tmp_path_factory.mktemp("dummy")
    inputs = write_dummy_inputs(base)
    cfg = DatasetConfig(
        mimic_dir=str(inputs["mimic"]),
        gem_path=str(inputs["gem"]),
        tabular_path=str(inputs["tabular"]),
        out_dir=str(base / "out"),
        report_dir=str(base / "report"),
        atc_cache=str(inputs["cache"]),
        offline=True,
        window_months=WINDOW,
        max_diagnoses=MAX_DX,
        max_prescriptions=MAX_RX,
    )
    summary = build_pretrain_dataset(cfg)
    splits = {s: load_records(base / "out" / f"{s}.jsonl.gz") for s in ("train", "val", "test")}
    return summary, splits, base


def test_patients_are_in_exactly_one_split(built):
    _, splits, _ = built
    ids = [r.subject_id for records in splits.values() for r in records]
    assert len(ids) == len(set(ids)) > 0


def test_every_token_has_five_subtokens_and_pad_only_at_the_end(built):
    _, splits, _ = built
    for records in splits.values():
        for r in records:
            for m in r.months:
                for token in (*m.diagnoses, *m.prescriptions):
                    assert len(token) == 5
                    pads = [level == "[PAD]" for level in token]
                    assert pads == sorted(pads), token  # no real level after a PAD


def test_diagnosis_levels_are_chapter_block_then_icd_prefixes(built):
    _, splits, _ = built
    for records in splits.values():
        for r in records:
            for m in r.months:
                for chapter, block, l3, l4, l5 in m.diagnoses:
                    assert chapter.startswith("CH") and (block == "[PAD]" or "-" in block)
                    assert l3 == "[PAD]" or len(l3) == 3
                    assert l4 == "[PAD]" or (len(l4) == 4 and l4.startswith(l3))
                    assert l5 == "[PAD]" or (len(l5) == 5 and l5.startswith(l4))


def test_window_limits_and_inclusion_rules(built):
    _, splits, _ = built
    for records in splits.values():
        for r in records:
            assert r.sex in ("M", "F") and r.age >= 0
            assert all(0 <= m.offset < WINDOW for m in r.months)
            assert not r.months or r.months[0].offset == 0  # the window starts at a kept month
            assert all(
                len(m.diagnoses) <= MAX_DX and len(m.prescriptions) <= MAX_RX for m in r.months
            )
            assert r.months  # at least one month ...
            assert all(m.diagnoses and m.prescriptions for m in r.months)  # ... each with both
    # ONE_KIND: the window is counted from March (the first month with both), not from January
    # (a diagnosis only), so the next February is inside it
    one_kind = next(r for rs in splits.values() for r in rs if r.subject_id == ONE_KIND)
    assert [m.offset for m in one_kind.months] == [0, 1, 11]  # March, April, next February


def test_nothing_is_dropped_silently(built):
    summary, splits, _ = built
    a = summary["attrition"]
    excluded = sum(v for k, v in a.items() if k.startswith("excluded_"))
    assert a["patients_with_events"] == a["patients_included"] + excluded
    assert a["patients_included"] == sum(len(v) for v in splits.values())
    # each excluded patient of the dummy data is excluded for the reason it was made for
    assert {k: v for k, v in a.items() if k.startswith("excluded_")} == EXPECTED_EXCLUSIONS
    assert a["patients_included"] == EXPECTED_INCLUDED
    assert sum(summary["diagnosis_mapping_per_distinct_code"].values()) > 0
    assert sum(summary["ndc_mapping_per_ndc_lookup"].values()) > 0


def test_summary_is_aggregate_only_and_apart_from_patient_data(built):
    summary, splits, base = built
    assert not (base / "out" / "summary.json").exists()
    text = (base / "report" / "summary.json").read_text()
    assert "subject_id" not in text
    for records in splits.values():
        for r in records:
            assert str(r.subject_id) not in text
    json.loads(text)
