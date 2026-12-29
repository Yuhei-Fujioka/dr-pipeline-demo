import pytest
from helpers import GEM_TEXT, TABULAR_XML

from drugrepo.data.icd import (
    DiagnosisMapper,
    IcdHierarchy,
    collapse,
    depth,
    load_gem_icd9_to_icd10,
)
from drugrepo.data.vocab import PAD


@pytest.fixture
def hierarchy(tmp_path):
    path = tmp_path / "tabular.xml"
    path.write_text(TABULAR_XML)
    return IcdHierarchy.from_tabular_xml(path)


@pytest.fixture
def gem(tmp_path):
    path = tmp_path / "I9gem.txt"
    path.write_text(GEM_TEXT)
    return load_gem_icd9_to_icd10(path)


def test_levels_use_chapter_block_and_prefixes(hierarchy):
    assert hierarchy.levels("E11.65") == ("CH04", "E10-E14", "E11", "E116", "E1165")
    assert hierarchy.levels("I10") == ("CH09", "I10-I16", "I10", PAD, PAD)
    # codes longer than 5 characters are cut to 5
    assert hierarchy.levels("E11652")[4] == "E1165"
    assert hierarchy.levels("Z99") is None


def test_gem_parsing(gem):
    assert gem["25000"] == ["E119"]
    assert gem["25002"] == ["E1165", "E1100"]
    assert gem["36570"] == []  # NoDx


def test_collapse_keeps_only_agreeing_levels(hierarchy):
    a, b = hierarchy.levels("E1165"), hierarchy.levels("E1100")
    merged = collapse([a, b])
    assert merged == ("CH04", "E10-E14", "E11", PAD, PAD)
    assert depth(merged) == 3
    assert collapse([a]) == a
    assert collapse([hierarchy.levels("I10"), hierarchy.levels("N189")]) is None


def test_diagnosis_mapper_handles_both_icd_versions(hierarchy, gem):
    mapper = DiagnosisMapper(hierarchy, gem)
    assert mapper("I10", 10) == ("CH09", "I10-I16", "I10", PAD, PAD)
    assert mapper("4019", 9) == ("CH09", "I10-I16", "I10", PAD, PAD)
    assert mapper("25002", 9) == ("CH04", "E10-E14", "E11", PAD, PAD)  # one-to-many
    assert mapper("25001", 9) is None  # candidates agree only up to the block (E10 vs E11)
    assert mapper("2503", 9) is None  # candidates in different chapters
    assert mapper("36570", 9) is None  # no ICD-10 equivalent
    assert mapper("99999", 9) is None  # not in the GEM
    assert mapper("Z99", 10) is None
    assert dict(mapper.stats) == {
        "icd10_mapped": 1,
        "icd9_one_to_one": 1,
        "icd9_one_to_many_collapsed": 1,
        "icd9_candidates_disagree_above_category": 1,
        "icd9_candidates_disagree_at_chapter": 1,
        "icd9_no_icd10_equivalent": 1,
        "icd9_not_in_gem": 1,
        "icd10_unknown_category": 1,
    }
    assert dict(mapper.collapsed_depth) == {3: 1}


def test_hierarchy_rejects_wrong_file(tmp_path):
    path = tmp_path / "x.xml"
    path.write_text("<root><chapter><name>1</name></chapter></root>")
    with pytest.raises(ValueError):
        IcdHierarchy.from_tabular_xml(path)


NESTED_XML = """<ICD10CM.tabular>
<chapter><name>2</name>
<sectionIndex>
<sectionRef first="C00" last="C96" id="C00-C96"/><sectionRef first="C50" last="C50" id="C50"/>
</sectionIndex>
<section id="C00-C96"/>
<section id="C00-C14"/>
<section id="C43-C44"><diag><name>C4A</name></diag></section>
<section id="C50"><diag><name>C50</name></diag></section>
</chapter>
<chapter><name>21</name>
<section id="Z30-Z39"><diag><name>Z30</name></diag><diag><name>Z3A</name></diag></section>
<section id="Z66"><diag><name>Z66</name></diag></section>
</chapter>
</ICD10CM.tabular>"""


def test_block_is_the_section_that_lists_the_category(tmp_path):
    path = tmp_path / "nested.xml"
    path.write_text(NESTED_XML)
    h = IcdHierarchy.from_tabular_xml(path)
    assert h.levels("C50.911") == ("CH02", "C50-C50", "C50", "C509", "C5091")  # not C00-C96
    assert h.levels("C4A.0")[1] == "C43-C44"
    assert h.levels("Z66") == ("CH21", "Z66-Z66", "Z66", PAD, PAD)  # a block of one category
    assert h.levels("Z3A.20")[1] == "Z30-Z39"  # sorts after Z39


def test_category_missing_from_the_table_gets_the_innermost_range(tmp_path):
    path = tmp_path / "nested.xml"
    path.write_text(NESTED_XML)
    h = IcdHierarchy.from_tabular_xml(path)
    assert h.chapter_block("C44") == ("CH02", "C43-C44")
    assert h.chapter_block("C10") == ("CH02", "C00-C14")  # both start at C00
    assert h.chapter_block("C90") == ("CH02", "C00-C96")
    assert h.chapter_block("U07") is None
