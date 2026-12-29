import pytest
from helpers import FakeRxNav

from drugrepo.data.atc import NdcAtcResolver, atc_tokens, normalize_ndc
from drugrepo.data.vocab import PAD


def test_normalize_ndc_restores_leading_zeros():
    assert normalize_ndc("71015523") == "00071015523"
    assert normalize_ndc("904678961.0") == "00904678961"
    assert normalize_ndc("00093717510") == "00093717510"
    for missing in (None, "", "0", "nan", float("nan"), "abc", "123456789012"):
        assert normalize_ndc(missing) is None


def test_atc_tokens_keep_every_class_including_combinations_and_pad_level5():
    classes = [
        ("C10AA", "HMG CoA reductase inhibitors"),
        ("C10BA", "Combinations of lipid agents"),
        ("C10AA", "HMG CoA reductase inhibitors"),  # duplicate from a second ingredient
        ("C10", "not a level-4 class"),
    ]
    assert atc_tokens(classes) == [
        ("C", "C10", "C10A", "C10AA", PAD),
        ("C", "C10", "C10B", "C10BA", PAD),
    ]


def test_resolver_looks_up_once_and_persists(tmp_path):
    cache = tmp_path / "cache.json"
    client = FakeRxNav()
    resolver = NdcAtcResolver(client, cache)
    first = resolver.resolve("00071015523")
    assert first == [("C", "C10", "C10A", "C10AA", PAD), ("C", "C10", "C10B", "C10BA", PAD)]
    calls = client.calls
    assert resolver.resolve("00071015523") == first
    assert client.calls == calls  # served from the cache
    assert resolver.resolve("99999999999") == []
    resolver.save()

    offline = NdcAtcResolver(None, cache, offline=True)
    assert offline.resolve("00071015523") == first
    assert offline.resolve("00093717510") == []  # never looked up, and offline
    assert dict(offline.stats) == {"mapped_ndc": 1, "not_in_cache": 1}


def test_prefetch_fills_the_cache_for_all_ndcs(tmp_path):
    client = FakeRxNav()
    resolver = NdcAtcResolver(client, tmp_path / "cache.json")
    resolver.prefetch(["00071015523", "00093717510", "99999999999"])
    calls = client.calls
    assert resolver.resolve("00093717510") == [("A", "A10", "A10B", "A10BA", PAD)]
    assert resolver.resolve("99999999999") == []
    assert client.calls == calls
    assert resolver.stats["unmapped_ndc_no_rxnorm_ingredient"] == 1


def test_offline_rejects_an_old_cache_format(tmp_path):
    cache = tmp_path / "cache.json"
    cache.write_text('{"00071015523": [["C", "C10", "C10A", "C10AA", "atorvastatin"]]}')
    with pytest.raises(ValueError, match="older format"):
        NdcAtcResolver(None, cache, offline=True)
