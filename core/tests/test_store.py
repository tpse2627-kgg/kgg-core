import threading
import unittest

import pytest
from rdflib import Literal, URIRef

from kgg_core import GraphStore, InMemoryGraphStore, Triple
from kgg_core.store import as_triples, check_pattern
from kgg_core.testing import ALICE, ALICE_KNOWS_BOB, ALL, BOB, KNOWS, GraphStoreContract

XSD_STRING = URIRef("http://www.w3.org/2001/XMLSchema#string")
XSD_INTEGER = URIRef("http://www.w3.org/2001/XMLSchema#integer")


class InMemoryGraphStoreTest(GraphStoreContract, unittest.TestCase):
    def make_store(self):
        return InMemoryGraphStore()


def test_in_memory_store_can_start_filled():
    store = InMemoryGraphStore(ALL)
    assert len(store) == len(ALL)
    assert repr(store) == f"InMemoryGraphStore({len(ALL)} triples)"


def test_triples_returns_an_iterator():
    store = InMemoryGraphStore([ALICE_KNOWS_BOB])
    result = store.triples()
    assert next(result) == ALICE_KNOWS_BOB
    assert next(result, None) is None


def test_triples_can_be_read_while_another_thread_writes():
    store = InMemoryGraphStore(ALL)

    class WritingPattern(URIRef):
        """Matches like ALICE, but lets another thread write during each comparison."""

        __hash__ = URIRef.__hash__

        def __eq__(self, other):
            new = Triple(BOB, KNOWS, URIRef(f"http://example.org/{len(store)}"))
            writer = threading.Thread(target=store.add, args=([new],))
            writer.start()
            writer.join()
            return str(self) == str(other)

    found = set(store.triples(subject=WritingPattern(ALICE)))

    assert found == {t for t in ALL if t.subject == ALICE}
    assert len(store) > len(ALL)


def test_graph_store_cannot_be_instantiated():
    with pytest.raises(TypeError):
        GraphStore()


def test_incomplete_store_cannot_be_instantiated():
    class OnlyAdd(GraphStore):
        def add(self, triples):
            return 0

    with pytest.raises(TypeError):
        OnlyAdd()


def test_as_triples_reads_an_iterator_into_a_list():
    assert as_triples(iter([ALICE_KNOWS_BOB])) == [ALICE_KNOWS_BOB]
    assert as_triples([]) == []


def test_as_triples_rejects_anything_but_triples():
    with pytest.raises(TypeError, match="expected a Triple, got tuple"):
        as_triples([ALICE_KNOWS_BOB, ALICE_KNOWS_BOB.as_tuple()])


def test_check_pattern_passes_terms_and_none_through():
    assert check_pattern(None, None, None) == (None, None, None)
    assert check_pattern(ALICE, KNOWS, BOB) == (ALICE, KNOWS, BOB)


def test_check_pattern_turns_xsd_string_into_a_plain_literal():
    _, _, obj = check_pattern(None, None, Literal("Bob", datatype=XSD_STRING))
    assert obj == Literal("Bob")
    assert obj.datatype is None


def test_check_pattern_keeps_other_literals():
    integer = Literal("42", datatype=XSD_INTEGER)
    assert check_pattern(None, None, integer)[2] == integer


def test_check_pattern_rejects_a_literal_as_subject_or_predicate():
    with pytest.raises(TypeError, match="subject"):
        check_pattern(Literal("x"), None, None)
    with pytest.raises(TypeError, match="predicate"):
        check_pattern(None, Literal("x"), None)
