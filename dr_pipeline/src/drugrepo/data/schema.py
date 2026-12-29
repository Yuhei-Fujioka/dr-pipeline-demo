"""MIMIC-IV (hosp module) tables and columns used by the pipeline.

Procedures are not used (see CLAUDE.md): the paper's procedure codes are Japanese medical
practice codes with no MIMIC-IV counterpart.
"""

TABLE_COLUMNS: dict[str, list[str]] = {
    "patients": ["subject_id", "gender", "anchor_age", "anchor_year"],
    "admissions": ["subject_id", "hadm_id", "admittime"],
    "diagnoses_icd": ["subject_id", "hadm_id", "seq_num", "icd_code", "icd_version"],
    "prescriptions": ["subject_id", "hadm_id", "starttime", "ndc"],
}

# Columns that must be read as text (leading zeros matter).
STRING_COLUMNS = {"icd_code": str, "ndc": str}
