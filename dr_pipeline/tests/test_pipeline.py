import gzip
import json

from helpers import GEM_TEXT, TABULAR_XML, FakeRxNav, mini_tables

from drugrepo.data.atc import NdcAtcResolver
from drugrepo.data.dataset import load_records
from drugrepo.data.monthly import Month, PatientRecord
from drugrepo.data.pipeline import DatasetConfig, _months_with_both, build_pretrain_dataset
from drugrepo.data.vocab import Vocab


def test_build_pretrain_dataset_end_to_end(tmp_path):
    hosp = tmp_path / "mimic" / "hosp"
    hosp.mkdir(parents=True)
    for name, df in mini_tables().items():
        with gzip.open(hosp / f"{name}.csv.gz", "wt") as f:
            df.to_csv(f, index=False)
    (tmp_path / "tabular.xml").write_text(TABULAR_XML)
    (tmp_path / "I9gem.txt").write_text(GEM_TEXT)

    # pre-fill the ATC cache so the run needs no network
    cache = tmp_path / "atc.json"
    resolver = NdcAtcResolver(FakeRxNav(), cache)
    for ndc in ("00071015523", "00093717510"):
        resolver.resolve(ndc)
    resolver.save()

    cfg = DatasetConfig(
        mimic_dir=str(tmp_path / "mimic"),
        gem_path=str(tmp_path / "I9gem.txt"),
        tabular_path=str(tmp_path / "tabular.xml"),
        out_dir=str(tmp_path / "out"),
        report_dir=str(tmp_path / "report"),
        atc_cache=str(cache),
        offline=True,
    )
    summary = build_pretrain_dataset(cfg)

    out = tmp_path / "out"
    for name in (
        "train.jsonl.gz",
        "val.jsonl.gz",
        "test.jsonl.gz",
        "vocab_diagnosis.json",
        "vocab_prescription.json",
    ):
        assert (out / name).exists()
    assert (tmp_path / "report" / "summary.json").exists()
    assert not (out / "summary.json").exists()  # reports stay apart from patient-level data
    assert sum(summary["n_patients"].values()) == 2
    assert summary["attrition"]["excluded_no_prescription"] == 1
    assert summary["ndc_mapping_per_ndc_lookup"]["mapped_ndc"] >= 2
    both = summary["months_with_diagnosis_and_prescription"]
    assert both["months"] == both["months_with_claims"]  # one-kind months are left out

    ids = [
        r.subject_id for s in ("train", "val", "test") for r in load_records(out / f"{s}.jsonl.gz")
    ]
    assert sorted(ids) == [1, 3]  # every patient in exactly one split

    train_all = {
        t for r in load_records(out / "train.jsonl.gz") for m in r.months for t in m.diagnoses
    }
    diag_vocab = Vocab.load(out / "vocab_diagnosis.json")
    assert all(level in diag_vocab.token_to_id for token in train_all for level in token)
    assert "C10AA" in Vocab.load(out / "vocab_prescription.json").token_to_id
    json.loads((tmp_path / "report" / "summary.json").read_text())  # valid JSON


def test_months_with_both_counts_months_holding_diagnosis_and_prescription():
    dx = ("I", "I10-I16", "I10", "PAD", "PAD")
    rx = ("C", "C10", "C10A", "C10AA", "PAD")
    records = [
        # diagnosis and prescription only in different months: no month with both
        PatientRecord(1, "F", 60.0, [Month(0, [dx], []), Month(3, [], [rx])]),
        # one month with both, one with a diagnosis only
        PatientRecord(2, "M", 70.0, [Month(0, [dx], [rx]), Month(1, [dx], [])]),
    ]
    stats = _months_with_both(records)
    assert stats["patients_without_any"] == 1
    assert stats["months"] == 1
    assert stats["months_with_claims"] == 4
    assert stats["per_patient"]["max"] == 1
