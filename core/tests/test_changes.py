import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from kgg_core import Changeset, InMemoryGraphStore, KnowledgeGraph, TripleNotFoundError
from kgg_core.testing import (
    ALICE_AGE,
    ALICE_KNOWS_BOB,
    ALICE_KNOWS_CAROL,
    ALICE_NAME,
    BOB_KNOWS_CAROL,
)


def make_graph(*triples):
    return KnowledgeGraph(InMemoryGraphStore(triples))


# --- add --------------------------------------------------------------------


def test_add_writes_triples_and_records_one_changeset():
    graph = make_graph()
    cs = graph.add([ALICE_KNOWS_BOB, ALICE_NAME], author="alice", source="test.ttl")

    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB, ALICE_NAME}
    assert cs.added == {ALICE_KNOWS_BOB, ALICE_NAME}
    assert cs.removed == frozenset()
    assert (cs.author, cs.source) == ("alice", "test.ttl")
    assert graph.history == (cs,)


def test_add_returns_only_triples_that_were_new():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.add([ALICE_KNOWS_BOB, ALICE_NAME], author="alice")

    assert cs.added == {ALICE_NAME}
    assert graph.history == (cs,)


def test_adding_only_duplicates_changes_nothing_and_is_not_recorded():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.add([ALICE_KNOWS_BOB], author="alice")

    assert cs.is_empty
    assert graph.history == ()
    assert len(graph.store) == 1


def test_add_accepts_any_iterable():
    graph = make_graph()
    graph.add(iter([ALICE_KNOWS_BOB]), author="alice")
    assert ALICE_KNOWS_BOB in graph.store


def test_add_of_nothing_is_not_recorded():
    graph = make_graph()
    assert graph.add([], author="alice").is_empty
    assert graph.history == ()


# --- delete -----------------------------------------------------------------


def test_delete_removes_triples_and_records_one_changeset():
    graph = make_graph(ALICE_KNOWS_BOB, ALICE_NAME)
    cs = graph.delete([ALICE_KNOWS_BOB], author="alice")

    assert set(graph.store.triples()) == {ALICE_NAME}
    assert cs.removed == {ALICE_KNOWS_BOB}
    assert cs.added == frozenset()
    assert graph.history == (cs,)


def test_delete_returns_only_triples_that_were_there():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.delete([ALICE_KNOWS_BOB, ALICE_NAME], author="alice")

    assert cs.removed == {ALICE_KNOWS_BOB}


def test_deleting_only_missing_triples_changes_nothing_and_is_not_recorded():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.delete([ALICE_NAME], author="alice")

    assert cs.is_empty
    assert graph.history == ()
    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB}


def test_delete_accepts_a_live_query_on_the_same_store():
    graph = make_graph(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, BOB_KNOWS_CAROL)
    alice = ALICE_KNOWS_BOB.subject
    cs = graph.delete(graph.store.triples(subject=alice), author="alice")

    assert cs.removed == {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL}
    assert set(graph.store.triples()) == {BOB_KNOWS_CAROL}


def test_delete_of_nothing_is_not_recorded():
    graph = make_graph(ALICE_KNOWS_BOB)
    assert graph.delete([], author="alice").is_empty
    assert graph.history == ()
    assert ALICE_KNOWS_BOB in graph.store


# --- update -----------------------------------------------------------------


def test_update_replaces_a_triple_in_one_changeset():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice", source="api")

    assert set(graph.store.triples()) == {ALICE_KNOWS_CAROL}
    assert cs.removed == {ALICE_KNOWS_BOB}
    assert cs.added == {ALICE_KNOWS_CAROL}
    assert (cs.author, cs.source) == ("alice", "api")
    assert graph.history == (cs,)


def test_update_of_a_missing_triple_raises_and_changes_nothing():
    graph = make_graph(ALICE_NAME)
    with pytest.raises(KeyError):
        graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")

    assert set(graph.store.triples()) == {ALICE_NAME}
    assert graph.history == ()


def test_update_to_the_same_triple_changes_nothing_and_is_not_recorded():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_BOB, author="alice")

    assert cs.is_empty
    assert graph.history == ()
    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB}


def test_update_to_a_triple_that_already_exists_only_removes_the_old_one():
    graph = make_graph(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL)
    cs = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")

    assert cs.removed == {ALICE_KNOWS_BOB}
    assert cs.added == frozenset()
    assert set(graph.store.triples()) == {ALICE_KNOWS_CAROL}


def test_update_of_a_missing_triple_to_itself_still_raises():
    graph = make_graph()
    with pytest.raises(KeyError):
        graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_BOB, author="alice")


def test_update_of_a_missing_triple_raises_triple_not_found_error():
    graph = make_graph()
    with pytest.raises(TripleNotFoundError) as error:
        graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")

    assert isinstance(error.value, KeyError)
    assert str(error.value) == f"triple to update is not in the graph: {ALICE_KNOWS_BOB.n3()}"


# --- apply ------------------------------------------------------------------


def test_apply_records_the_effective_changeset_with_the_same_metadata():
    graph = make_graph(ALICE_KNOWS_BOB)
    given = Changeset.create(
        added=[ALICE_KNOWS_BOB, ALICE_NAME], removed=[ALICE_AGE], author="bot", source="import"
    )
    cs = graph.apply(given)

    assert (cs.id, cs.author, cs.timestamp, cs.source) == (
        given.id,
        given.author,
        given.timestamp,
        given.source,
    )
    assert cs.added == {ALICE_NAME}
    assert cs.removed == frozenset()
    assert graph.history == (cs,)


def test_apply_of_an_empty_changeset_is_not_recorded():
    graph = make_graph()
    cs = graph.apply(Changeset.create(author="alice"))

    assert cs.is_empty
    assert graph.history == ()


def test_applying_the_same_changeset_twice_raises_and_changes_nothing():
    graph = make_graph()
    cs = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    graph.apply(cs)
    graph.delete([ALICE_KNOWS_BOB], author="alice")

    with pytest.raises(ValueError):
        graph.apply(cs)
    assert len(graph.store) == 0
    assert len(graph.history) == 2


def test_applying_a_changeset_from_the_stored_history_raises():
    earlier = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    graph = KnowledgeGraph(InMemoryGraphStore(), history=[earlier])

    with pytest.raises(ValueError):
        graph.apply(earlier)
    assert len(graph.store) == 0


def test_a_changeset_that_changed_nothing_cannot_be_applied_again():
    graph = make_graph(ALICE_KNOWS_BOB)
    cs = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    assert graph.apply(cs).is_empty
    graph.delete([ALICE_KNOWS_BOB], author="alice")

    with pytest.raises(ValueError):
        graph.apply(cs)
    assert len(graph.store) == 0


# --- history ----------------------------------------------------------------


def test_history_keeps_changesets_in_the_order_they_were_applied():
    graph = make_graph()
    first = graph.add([ALICE_KNOWS_BOB], author="alice")
    second = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="bob")
    third = graph.delete([ALICE_KNOWS_CAROL], author="carol")

    assert [cs.id for cs in graph.history] == [first.id, second.id, third.id]
    assert len(graph.store) == 0


def test_every_write_gets_its_own_id():
    graph = make_graph()
    first = graph.add([ALICE_KNOWS_BOB], author="alice")
    second = graph.add([ALICE_NAME], author="alice")

    assert isinstance(first.id, uuid.UUID)
    assert first.id != second.id


def test_history_cannot_be_changed_from_outside():
    graph = make_graph()
    graph.add([ALICE_KNOWS_BOB], author="alice")

    with pytest.raises(AttributeError):
        graph.history.append(None)
    assert len(graph.history) == 1


def test_graph_can_continue_a_stored_history():
    earlier = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    graph = KnowledgeGraph(InMemoryGraphStore([ALICE_KNOWS_BOB]), history=[earlier])
    later = graph.add([ALICE_NAME], author="alice")

    assert graph.history == (earlier, later)


def test_stored_history_with_a_duplicate_id_raises():
    earlier = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    with pytest.raises(ValueError):
        KnowledgeGraph(InMemoryGraphStore(), history=[earlier, earlier])


def test_empty_changesets_in_a_stored_history_only_block_their_id():
    empty = Changeset.create(author="alice")
    earlier = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")
    graph = KnowledgeGraph(InMemoryGraphStore([ALICE_KNOWS_BOB]), history=[empty, earlier])

    assert graph.history == (earlier,)
    with pytest.raises(ValueError):
        graph.apply(empty)


# --- invalid input ----------------------------------------------------------


def test_invalid_author_raises_and_changes_nothing():
    graph = make_graph()
    with pytest.raises(ValueError):
        graph.add([ALICE_KNOWS_BOB], author="  ")

    assert len(graph.store) == 0
    assert graph.history == ()


def test_non_triples_raise_and_change_nothing():
    graph = make_graph()
    with pytest.raises(TypeError):
        graph.add([ALICE_KNOWS_BOB, ("s", "p", "o")], author="alice")

    assert len(graph.store) == 0
    assert graph.history == ()


def test_update_to_a_non_triple_raises_and_changes_nothing():
    graph = make_graph(ALICE_KNOWS_BOB)
    with pytest.raises(TypeError):
        graph.update(ALICE_KNOWS_BOB, ("s", "p", "o"), author="alice")

    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB}
    assert graph.history == ()


def test_update_from_a_non_triple_raises_type_error():
    graph = make_graph(ALICE_KNOWS_BOB)
    with pytest.raises(TypeError):
        graph.update(("s", "p", "o"), ALICE_KNOWS_CAROL, author="alice")


# --- parallel writes --------------------------------------------------------

# How long a paused write waits for the other one. With the lock the other write
# cannot get in between, so the pause always ends after this time.
PAUSE = 0.3


def test_parallel_updates_of_the_same_triple_succeed_only_once():
    both_checked = threading.Barrier(2)

    class PausingStore(InMemoryGraphStore):
        def __contains__(self, triple):
            found = super().__contains__(triple)
            if triple == ALICE_KNOWS_BOB:
                try:
                    both_checked.wait(PAUSE)
                except threading.BrokenBarrierError:
                    pass
            return found

    graph = KnowledgeGraph(PausingStore([ALICE_KNOWS_BOB]))

    with ThreadPoolExecutor(2) as pool:
        first = pool.submit(graph.update, ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")
        second = pool.submit(graph.update, ALICE_KNOWS_BOB, BOB_KNOWS_CAROL, author="bob")
        errors = [first.exception(), second.exception()]

    assert [type(e) for e in errors if e] == [TripleNotFoundError]
    assert len(graph.store) == 1
    assert len(graph.history) == 1


class PausingAfterApplyStore(InMemoryGraphStore):
    """Pauses the first write after it changed the store, until another write is done."""

    def __init__(self):
        super().__init__()
        self.first_applied = threading.Event()
        self.other_done = threading.Event()

    def apply(self, changeset):
        effective = super().apply(changeset)
        if not self.first_applied.is_set():
            self.first_applied.set()
            self.other_done.wait(PAUSE)
        return effective


def test_parallel_writes_are_recorded_in_the_order_they_were_applied():
    store = PausingAfterApplyStore()
    graph = KnowledgeGraph(store)

    with ThreadPoolExecutor(1) as pool:
        add = pool.submit(graph.add, [ALICE_KNOWS_BOB], author="alice")
        assert store.first_applied.wait(5)
        deleted = graph.delete([ALICE_KNOWS_BOB], author="bob")
        store.other_done.set()
        added = add.result()

    assert deleted.removed == {ALICE_KNOWS_BOB}
    assert graph.history == (added, deleted)


def test_parallel_applies_of_the_same_changeset_succeed_only_once():
    store = PausingAfterApplyStore()
    graph = KnowledgeGraph(store)
    cs = Changeset.create(added=[ALICE_KNOWS_BOB], author="alice")

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(graph.apply, cs)
        assert store.first_applied.wait(5)
        with pytest.raises(ValueError):
            graph.apply(cs)
        store.other_done.set()

    assert first.result() == cs
    assert graph.history == (cs,)


@pytest.mark.parametrize("method", ["add", "delete"])
def test_parallel_writes_are_recorded_in_the_order_of_their_timestamps(method, monkeypatch):
    graph = make_graph(ALICE_KNOWS_BOB) if method == "delete" else make_graph()
    create = Changeset.create
    created = []
    first_created = threading.Event()
    other_done = threading.Event()

    def pausing_create(**kwargs):
        changeset = create(**kwargs)
        created.append(changeset.id)
        if not first_created.is_set():
            first_created.set()
            other_done.wait(PAUSE)
        return changeset

    monkeypatch.setattr(Changeset, "create", pausing_create)
    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(getattr(graph, method), [ALICE_KNOWS_BOB], author="alice")
        assert first_created.wait(5)
        graph.add([ALICE_NAME], author="bob")
        other_done.set()
        first.result()

    # Compare creation order, because two timestamps can tie.
    assert [cs.id for cs in graph.history] == created
