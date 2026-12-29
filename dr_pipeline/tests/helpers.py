"""Small hand-made fixtures that mimic the real file formats."""

from __future__ import annotations

import pandas as pd

TABULAR_XML = """<?xml version="1.0" encoding="UTF-8"?>
<ICD10CM.tabular>
<chapter><name>4</name><desc>Endocrine (E00-E89)</desc>
<sectionIndex>
<sectionRef first="E10" last="E14" id="E10-E14">Diabetes mellitus</sectionRef>
</sectionIndex>
<section id="E10-E14"><desc>Diabetes mellitus</desc>
<diag><name>E11</name><desc>Type 2 diabetes mellitus</desc></diag>
</section>
</chapter>
<chapter><name>9</name><desc>Circulatory (I00-I99)</desc>
<sectionIndex>
<sectionRef first="I10" last="I16" id="I10-I16">Hypertensive diseases</sectionRef>
</sectionIndex>
</chapter>
<chapter><name>14</name><desc>Genitourinary (N00-N99)</desc>
<sectionIndex>
<sectionRef first="N17" last="N19" id="N17-N19">Renal failure</sectionRef>
</sectionIndex>
</chapter>
</ICD10CM.tabular>
"""

# icd9, icd10, flags (CRLF like the real file)
GEM_TEXT = (
    "4019  I10    00000\r\n"
    "25000 E119   00000\r\n"
    "25002 E1165  10000\r\n"
    "25002 E1100  10000\r\n"
    "25001 E1010  10000\r\n"
    "25001 E1100  10000\r\n"
    "5859  N189   00000\r\n"
    "2503  I10    10000\r\n"
    "2503  N189   10000\r\n"
    "36570 NoDx   11000\r\n"
)


class FakeRxNav:
    """NDC -> ingredient -> ATC classes, with call counting."""

    ingredients = {
        "00071015523": [("83367", "atorvastatin")],
        "00093717510": [("6809", "metformin")],
    }
    atc = {
        "83367": [
            ("C10AA", "HMG CoA reductase inhibitors"),
            ("C10BA", "Combinations of various lipid modifying agents"),
        ],
        "6809": [("A10BA", "Biguanides")],
    }

    def __init__(self):
        self.calls = 0

    def ndc_to_ingredients(self, ndc11: str):
        self.calls += 1
        return self.ingredients.get(ndc11, [])

    def ingredient_atc(self, rxcui: str):
        self.calls += 1
        return self.atc.get(rxcui, [])


def mini_tables() -> dict[str, pd.DataFrame]:
    """Three patients.

    1: two admissions (Jan, Mar of one year) -> kept; ICD-9 and ICD-10 diagnoses, duplicates.
    2: diagnoses but no prescriptions -> excluded.
    3: second admission 14 months after the first -> that admission is outside the window.
    """
    return {
        "patients": pd.DataFrame(
            {
                "subject_id": [1, 2, 3],
                "gender": ["M", "F", "F"],
                "anchor_age": [60, 70, 40],
                "anchor_year": [2150, 2150, 2150],
            }
        ),
        "admissions": pd.DataFrame(
            {
                "subject_id": [1, 1, 2, 3, 3],
                "hadm_id": [10, 11, 20, 30, 31],
                "admittime": [
                    "2150-01-05 10:00:00",
                    "2150-03-20 09:00:00",
                    "2150-02-01 08:00:00",
                    "2150-01-10 08:00:00",
                    "2151-03-10 08:00:00",
                ],
            }
        ),
        "diagnoses_icd": pd.DataFrame(
            {
                "subject_id": [1, 1, 1, 1, 2, 3, 3],
                "hadm_id": [10, 10, 10, 11, 20, 30, 31],
                "seq_num": [1, 2, 3, 1, 1, 1, 1],
                "icd_code": ["25000", "I10", "4019", "I10", "N189", "I10", "N189"],
                "icd_version": [9, 10, 9, 10, 10, 10, 10],
            }
        ),
        "prescriptions": pd.DataFrame(
            {
                "subject_id": [1, 1, 1, 3, 3],
                "hadm_id": [10, 10, 11, 30, 31],
                "starttime": [
                    "2150-01-05 12:00:00",
                    "2150-01-06 12:00:00",
                    "2150-03-20 12:00:00",
                    "2150-01-10 12:00:00",
                    "2151-03-10 12:00:00",
                ],
                "ndc": ["71015523", "93717510", "71015523.0", "93717510", "93717510"],
            }
        ),
    }
