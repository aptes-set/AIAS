"""A5-6：事实去重的通配归一测试。"""
from __future__ import annotations

from app.planner.facts import FactStore


def test_specific_upgrades_wildcard():
    store = FactStore()
    store.add("can_read_file", {"path": "*"}, rule="lfi")
    store.add("can_read_file", {"path": "/srv/lab-files/secret.txt"}, rule="lfi")
    facts = store.positive()
    assert len(facts) == 1
    assert facts[0].args_dict["path"] == "/srv/lab-files/secret.txt"


def test_wildcard_does_not_downgrade_specific():
    store = FactStore()
    store.add("can_read_file", {"path": "/srv/lab-files/secret.txt"})
    store.add("can_read_file", {"path": "*"})
    facts = store.positive()
    assert len(facts) == 1
    assert facts[0].args_dict["path"] == "/srv/lab-files/secret.txt"


def test_different_specific_values_are_two_facts():
    store = FactStore()
    store.add("can_read_file", {"path": "/a"})
    store.add("can_read_file", {"path": "/b"})
    assert {f.args_dict["path"] for f in store.positive()} == {"/a", "/b"}


def test_equal_value_higher_confidence_wins():
    store = FactStore()
    store.add("can_read_file", {"path": "/a"}, confidence=0.5)
    store.add("can_read_file", {"path": "/a"}, confidence=0.9)
    assert len(store.positive()) == 1
    assert store.all()[0].confidence == 0.9


def test_other_predicates_are_not_collapsed():
    store = FactStore()
    store.add("can_read_file", {"path": "*"})
    store.add("can_write_file", {"path": "*"})
    assert {f.predicate for f in store.positive()} == {"can_read_file", "can_write_file"}


def test_negative_facts_stay_exact():
    store = FactStore()
    store.negate("can_read_file", {"path": "*"}, rule="blocked")
    store.add("can_read_file", {"path": "/x"})
    assert len(store.negative()) == 1
    assert len(store.positive()) == 1


def test_dedupe_survives_roundtrip():
    store = FactStore()
    store.add("can_read_file", {"path": "/a"})
    restored = FactStore.load(store.dump())
    restored.add("can_read_file", {"path": "*"})
    facts = restored.positive()
    assert len(facts) == 1
    assert facts[0].args_dict["path"] == "/a"
