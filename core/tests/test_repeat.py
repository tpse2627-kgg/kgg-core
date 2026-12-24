"""Repeating a write with the same changeset id changes nothing and gives back the stored one."""

import threading
import uuid
from concurrent.futures import ThreadPoolExecutor

import pytest

from kgg_core import Changeset, ChangesetExistsError, InMemoryGraphStore, KnowledgeGraph
from kgg_core.testing import ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME


def make_graph(*triples):
    return KnowledgeGraph(InMemoryGraphStore(triples))


def write(graph, method, id):
    """Write ALICE_KNOWS_BOB with *method*: add it, delete it or update it to ALICE_KNOWS_CAROL."""
    if method == "update":
        return graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice", id=id)
    return getattr(graph, method)([ALICE_KNOWS_BOB], author="alice", id=id)


def start_for(method):
    """The graph *method* changes something in."""
    return make_graph() if method == "add" else make_graph(ALICE_KNOWS_BOB)


# --- first write ------------------------------------------------------------


@pytest.mark.parametrize("method", ["add", "delete", "update"])
def test_a_write_with_an_id_records_the_changeset_under_that_id(method):
    graph = start_for(method)
    id = uuid.uuid4()
    cs = write(graph, method, id)

    assert cs.id == id
    assert graph.history == (cs,)


# --- repeated writes --------------------------------------------------------


@pytest.mark.parametrize("method", ["add", "delete"])
def test_repeating_a_write_changes_nothing_and_gives_back_the_stored_changeset(method):
    graph = start_for(method)
    id = uuid.uuid4()
    first = write(graph, method, id)
    triples_after_first = set(graph.store.triples())

    with pytest.raises(ChangesetExistsError) as error:
        write(graph, method, id)

    assert isinstance(error.value, ValueError)
    assert error.value.changeset == first
    assert set(graph.store.triples()) == triples_after_first
    assert graph.history == (first,)


def test_repeating_an_update_gives_back_the_stored_changeset_not_triple_not_found():
    graph = make_graph(ALICE_KNOWS_BOB)
    id = uuid.uuid4()
    first = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice", id=id)

    # The old triple is gone now, but the id is checked first.
    with pytest.raises(ChangesetExistsError) as error:
        graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice", id=id)

    assert error.value.changeset == first
    assert set(graph.store.triples()) == {ALICE_KNOWS_CAROL}
    assert graph.history == (first,)


def test_repeating_a_write_that_changed_nothing_gives_back_the_empty_changeset():
    graph = make_graph(ALICE_KNOWS_BOB)
    id = uuid.uuid4()
    first = graph.add([ALICE_KNOWS_BOB], author="alice", id=id)
    graph.delete([ALICE_KNOWS_BOB], author="bob")

    with pytest.raises(ChangesetExistsError) as error:
        graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    assert first.is_empty
    assert error.value.changeset == first
    assert ALICE_KNOWS_BOB not in graph.store


def test_a_repeated_delete_does_not_remove_what_another_client_added_in_between():
    # The example from the issue. Client 1 deletes X, which is not there, and
    # loses the answer. Client 2 adds X. Client 1 repeats its delete.
    graph = make_graph()
    id = uuid.uuid4()
    first = graph.delete([ALICE_KNOWS_BOB], author="client1", id=id)
    added = graph.add([ALICE_KNOWS_BOB], author="client2")

    with pytest.raises(ChangesetExistsError) as error:
        graph.delete([ALICE_KNOWS_BOB], author="client1", id=id)

    assert error.value.changeset == first
    assert ALICE_KNOWS_BOB in graph.store
    assert graph.history == (added,)


def test_the_same_id_with_other_content_still_counts_as_a_repeat():
    graph = make_graph(ALICE_NAME)
    id = uuid.uuid4()
    first = graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    with pytest.raises(ChangesetExistsError) as error:
        graph.delete([ALICE_NAME], author="bob", id=id)

    assert error.value.changeset == first
    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB, ALICE_NAME}
    assert graph.history == (first,)


@pytest.mark.parametrize("empty", [False, True], ids=["changed", "changed_nothing"])
def test_a_repeat_is_recognised_after_a_restart(empty):
    graph = make_graph(ALICE_KNOWS_BOB) if empty else make_graph()
    id = uuid.uuid4()
    first = graph.add([ALICE_KNOWS_BOB], author="alice", id=id)
    assert first.is_empty == empty

    # A restart builds a new graph from the stored history, which keeps empty
    # changesets too.
    restarted = KnowledgeGraph(InMemoryGraphStore([ALICE_KNOWS_BOB]), history=[first])
    with pytest.raises(ChangesetExistsError) as error:
        restarted.add([ALICE_KNOWS_BOB], author="alice", id=id)

    assert error.value.changeset == first


def test_applying_a_known_changeset_gives_back_the_stored_one():
    graph = make_graph(ALICE_KNOWS_BOB)
    given = Changeset.create(added=[ALICE_KNOWS_BOB, ALICE_NAME], author="alice")
    first = graph.apply(given)

    with pytest.raises(ChangesetExistsError) as error:
        graph.apply(given)

    # The stored changeset only has what really changed, not what was asked for.
    assert first.added == {ALICE_NAME}
    assert error.value.changeset == first
    assert graph.history == (first,)


def test_empty_changesets_still_do_not_show_in_the_history():
    graph = make_graph(ALICE_KNOWS_BOB)
    id = uuid.uuid4()
    graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    with pytest.raises(ChangesetExistsError):
        graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    assert graph.history == ()


# --- failures and parallel writes -------------------------------------------


class FailingOnceStore(InMemoryGraphStore):
    """Fails the first write, like a database that is briefly unreachable."""

    def __init__(self):
        super().__init__()
        self.failed = False

    def apply(self, changeset):
        if not self.failed:
            self.failed = True
            raise RuntimeError("store unreachable")
        return super().apply(changeset)


def test_a_write_whose_store_failed_can_be_repeated_with_the_same_id():
    graph = KnowledgeGraph(FailingOnceStore())
    id = uuid.uuid4()
    with pytest.raises(RuntimeError):
        graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    cs = graph.add([ALICE_KNOWS_BOB], author="alice", id=id)

    assert cs.id == id
    assert ALICE_KNOWS_BOB in graph.store
    assert graph.history == (cs,)


# How long the paused write waits for the other one. With the lock the other
# write cannot get in between, so the pause always ends after this time.
PAUSE = 0.3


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


def test_parallel_writes_with_the_same_id_succeed_only_once():
    store = PausingAfterApplyStore()
    graph = KnowledgeGraph(store)
    id = uuid.uuid4()

    with ThreadPoolExecutor(1) as pool:
        first = pool.submit(graph.add, [ALICE_KNOWS_BOB], author="alice", id=id)
        assert store.first_applied.wait(5)
        with pytest.raises(ChangesetExistsError) as error:
            graph.add([ALICE_KNOWS_BOB], author="alice", id=id)
        store.other_done.set()

    assert error.value.changeset == first.result()
    assert graph.history == (first.result(),)
