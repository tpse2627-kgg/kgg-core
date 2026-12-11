import pytest
from rdflib import Literal, URIRef

from kgg_core import HistoryEntry, InMemoryGraphStore, KnowledgeGraph, Triple, changes_of
from kgg_core.testing import (
    ALICE,
    ALICE_KNOWS_BOB,
    ALICE_NAME,
    BOB,
    BOB_KNOWS_CAROL,
    CAROL,
    NAME,
)


def make_graph():
    return KnowledgeGraph(InMemoryGraphStore())


def operations(entries):
    return [entry.operation for entry in entries]


# --- triple -----------------------------------------------------------------


def test_entry_has_id_timestamp_author_and_operation():
    graph = make_graph()
    cs = graph.add([ALICE_KNOWS_BOB], author="alice")

    assert graph.changes_of(ALICE_KNOWS_BOB) == [
        HistoryEntry(cs.id, cs.timestamp, "alice", "added")
    ]


def test_triple_added_and_removed_oldest_first():
    graph = make_graph()
    added = graph.add([ALICE_KNOWS_BOB], author="alice")
    removed = graph.delete([ALICE_KNOWS_BOB], author="bob")

    entries = graph.changes_of(ALICE_KNOWS_BOB)

    assert [entry.changeset_id for entry in entries] == [added.id, removed.id]
    assert operations(entries) == ["added", "removed"]
    assert [entry.author for entry in entries] == ["alice", "bob"]


def test_triple_ignores_changesets_of_other_triples():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.add([BOB_KNOWS_CAROL], author="alice")

    assert operations(graph.changes_of(BOB_KNOWS_CAROL)) == ["added"]


def test_triple_never_in_the_history_has_no_entries():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB], author="alice")

    assert graph.changes_of(BOB_KNOWS_CAROL) == []


# --- subject ----------------------------------------------------------------


def test_subject_lists_changesets_of_all_its_triples():
    graph = make_graph()
    first = graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.add([BOB_KNOWS_CAROL], author="bob")
    second = graph.add([ALICE_NAME], author="alice")

    entries = graph.changes_of(ALICE)

    assert [entry.changeset_id for entry in entries] == [first.id, second.id]
    assert operations(entries) == ["added", "added"]


def test_subject_update_is_one_updated_entry():
    graph = make_graph()
    graph.add([ALICE_NAME], author="alice")
    new_name = Triple(ALICE, NAME, Literal("Alice Smith"))
    graph.update(ALICE_NAME, new_name, author="alice")

    assert operations(graph.changes_of(ALICE)) == ["added", "updated"]
    assert operations(graph.changes_of(ALICE_NAME)) == ["added", "removed"]
    assert operations(graph.changes_of(new_name)) == ["added"]


def test_subject_removed():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB, ALICE_NAME], author="alice")
    graph.delete([ALICE_KNOWS_BOB], author="alice")

    assert operations(graph.changes_of(ALICE)) == ["added", "removed"]


def test_subject_does_not_match_triples_with_it_as_object():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB, BOB_KNOWS_CAROL], author="alice")

    assert graph.changes_of(CAROL) == []
    assert operations(graph.changes_of(BOB)) == ["added"]


# --- function and errors ----------------------------------------------------


def test_function_reads_any_history():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB], author="alice")

    assert changes_of(graph.history, ALICE) == graph.changes_of(ALICE)
    assert changes_of([], ALICE) == []


@pytest.mark.parametrize("target", [str(ALICE), (ALICE, NAME, BOB), None])
def test_target_must_be_a_triple_or_uriref(target):
    with pytest.raises(TypeError):
        changes_of([], target)


def test_invalid_subject_iri_is_rejected():
    with pytest.raises(ValueError, match="not a valid absolute IRI"):
        changes_of([], URIRef("not an iri"))
