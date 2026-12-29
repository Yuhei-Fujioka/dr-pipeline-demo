"""No value from the patient tables may reach the screen, whichever column is malformed."""

import json

import pytest
from helpers import GEM_TEXT, TABULAR_XML, FakeRxNav, mini_tables

from drugrepo.cli import main
from drugrepo.data.atc import CACHE_FORMAT, NdcAtcResolver

ODD = "ZQ-7391"


def run(tmp_path, tables):
    (tmp_path / "hosp").mkdir()
    for name, table in tables.items():
        table.to_csv(tmp_path / "hosp" / f"{name}.csv.gz", index=False)
    (tmp_path / "gem.txt").write_text(GEM_TEXT)
    (tmp_path / "tabular.xml").write_text(TABULAR_XML)
    cache = {
        "format": CACHE_FORMAT,
        "ndc_ingredients": FakeRxNav.ingredients,
        "ingredient_atc": FakeRxNav.atc,
    }
    (tmp_path / "atc.json").write_text(json.dumps(cache))
    paths = {
        "mimic-dir": tmp_path,
        "gem-path": tmp_path / "gem.txt",
        "tabular-path": tmp_path / "tabular.xml",
        "atc-cache": tmp_path / "atc.json",
        "out-dir": tmp_path / "out",
        "report-dir": tmp_path / "report",
    }
    main(["build-dataset", "--offline", *(f"--{k}={v}" for k, v in paths.items())])


COLUMNS = [(name, column) for name, table in mini_tables().items() for column in table]


@pytest.mark.parametrize(("name", "column"), COLUMNS)
def test_malformed_value_is_never_printed(tmp_path, capsys, name, column):
    tables = mini_tables()
    table = tables[name].astype({column: object})
    table.loc[len(table) - 1, column] = ODD
    tables[name] = table
    try:
        run(tmp_path, tables)
    except SystemExit as stop:
        assert stop.code == 1
    out, err = capsys.readouterr()
    assert ODD not in out + err
    assert out or err.startswith("error: ")


def test_interrupt_during_an_error_does_not_print_the_error(tmp_path, capsys, monkeypatch):
    def interrupted(self):
        raise KeyboardInterrupt

    monkeypatch.setattr(NdcAtcResolver, "save", interrupted)  # runs while the error unwinds
    tables = mini_tables()
    tables["diagnoses_icd"] = tables["diagnoses_icd"].astype({"icd_version": object})
    tables["diagnoses_icd"].loc[6, "icd_version"] = ODD
    with pytest.raises(SystemExit) as stop:
        run(tmp_path, tables)
    assert stop.value.code == 130
    assert capsys.readouterr().err == "error: interrupted\n"


@pytest.mark.parametrize("value", ["2151-03-11", "2151-13-45 07:39:10"])
@pytest.mark.parametrize(
    ("name", "column"), [("prescriptions", "starttime"), ("admissions", "admittime")]
)
def test_malformed_time_is_reported_by_column_and_count(tmp_path, capsys, name, column, value):
    tables = mini_tables()
    tables[name].loc[4, column] = value
    with pytest.raises(SystemExit):
        run(tmp_path, tables)
    err = capsys.readouterr().err
    assert f"{name}.{column}: 1 of 5 values" in err
    assert value not in err
