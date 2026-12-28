import uuid
from dataclasses import replace
from datetime import UTC, datetime, timedelta

import pytest

from kgg_core import (
    Changeset,
    ChangesetNotFoundError,
    InMemoryGraphStore,
    KnowledgeGraph,
    RevertConflictError,
)
from kgg_core.testing import ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME, BOB_KNOWS_CAROL

T0 = datetime(2026, 12, 6, 20, tzinfo=UTC)


def make_graph(*triples):
    return KnowledgeGraph(InMemoryGraphStore(triples))


def test_revert_of_an_add_removes_the_triples():
    graph = make_graph()
    graph.add([ALICE_NAME], author="alice")
    added = graph.add([ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL], author="alice")

    cs = graph.revert(added.id, author="bob", source="undo")

    assert set(graph.store.triples()) == {ALICE_NAME}
    assert cs.removed == {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL}
    assert cs.added == frozenset()
    assert (cs.author, cs.source) == ("bob", "undo")


def test_revert_of_a_delete_adds_the_triples_back():
    graph = make_graph(ALICE_KNOWS_BOB, ALICE_NAME)
    deleted = graph.delete([ALICE_KNOWS_BOB], author="alice")

    cs = graph.revert(deleted.id, author="alice")

    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB, ALICE_NAME}
    assert cs.added == {ALICE_KNOWS_BOB}


def test_revert_of_an_update_brings_the_old_triple_back():
    graph = make_graph(ALICE_KNOWS_BOB)
    updated = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")

    cs = graph.revert(updated.id, author="alice")

    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB}
    assert (cs.added, cs.removed) == ({ALICE_KNOWS_BOB}, {ALICE_KNOWS_CAROL})


def test_revert_keeps_the_old_changeset_and_adds_a_new_one():
    graph = make_graph()
    added = graph.add([ALICE_KNOWS_BOB], author="alice")

    cs = graph.revert(added.id, author="alice")

    assert graph.history == (added, cs)


def test_revert_leaves_later_changes_alone():
    graph = make_graph()
    first = graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.add([BOB_KNOWS_CAROL], author="alice")

    graph.revert(first.id, author="alice")

    assert set(graph.store.triples()) == {BOB_KNOWS_CAROL}


def test_revert_after_a_later_update_raises_and_changes_nothing():
    # A -> B, then B -> C: reverting the first would leave A and C side by side.
    graph = make_graph(ALICE_KNOWS_BOB)
    first = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="alice")
    graph.update(ALICE_KNOWS_CAROL, BOB_KNOWS_CAROL, author="alice")
    history = graph.history

    with pytest.raises(RevertConflictError, match="later changes touched") as error:
        graph.revert(first.id, author="alice")

    assert error.value.triples == {ALICE_KNOWS_CAROL}
    assert ALICE_KNOWS_CAROL.n3() in str(error.value)
    assert set(graph.store.triples()) == {BOB_KNOWS_CAROL}
    assert graph.history == history


def test_revert_when_a_removed_triple_is_back_raises():
    graph = make_graph(ALICE_KNOWS_BOB)
    deleted = graph.delete([ALICE_KNOWS_BOB], author="alice")
    graph.add([ALICE_KNOWS_BOB], author="alice")

    with pytest.raises(RevertConflictError) as error:
        graph.revert(deleted.id, author="alice")

    assert error.value.triples == {ALICE_KNOWS_BOB}


def test_reverting_twice_raises():
    graph = make_graph()
    added = graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.revert(added.id, author="alice")

    with pytest.raises(RevertConflictError):
        graph.revert(added.id, author="alice")


def test_revert_of_an_unknown_id_is_not_found():
    graph = make_graph()

    with pytest.raises(ChangesetNotFoundError):
        graph.revert(uuid.uuid4(), author="alice")


def test_revert_needs_a_changeset_id():
    graph = make_graph()

    with pytest.raises(TypeError, match="must be a UUID"):
        graph.revert(datetime.now(UTC), author="alice")


# --- rollback ---------------------------------------------------------------


def three_changes():
    # Fixed timestamps a minute apart: two quick writes can get the same time
    # from the clock, and then a rollback to the time of one includes the next.
    graph = make_graph()
    changes = [
        {"added": [ALICE_KNOWS_BOB]},
        {"removed": [ALICE_KNOWS_BOB], "added": [ALICE_KNOWS_CAROL]},
        {"added": [ALICE_NAME, BOB_KNOWS_CAROL]},
    ]
    written = [
        graph.apply(
            replace(Changeset.create(author="alice", **change), timestamp=T0 + timedelta(minutes=n))
        )
        for n, change in enumerate(changes)
    ]
    return graph, *written


def test_rollback_to_a_changeset_brings_back_its_state():
    graph, first, _, _ = three_changes()

    cs = graph.rollback(first.id, author="bob", source="undo")

    assert set(graph.store.triples()) == {ALICE_KNOWS_BOB}
    assert cs.added == {ALICE_KNOWS_BOB}
    assert cs.removed == {ALICE_KNOWS_CAROL, ALICE_NAME, BOB_KNOWS_CAROL}
    assert (cs.author, cs.source) == ("bob", "undo")


def test_rollback_keeps_the_history_and_adds_one_changeset():
    graph, first, second, third = three_changes()

    cs = graph.rollback(first.id, author="alice")

    assert graph.history == (first, second, third, cs)


def test_rollback_gives_the_same_graph_as_replay():
    # A fresh graph for every point, so no rollback starts where an earlier one ended.
    for name in ("first", "second", "time"):
        graph, first, second, _ = three_changes()
        point = {"first": first.id, "second": second.id, "time": second.timestamp}[name]
        expected = set(graph.replay(point).triples())

        cs = graph.rollback(point, author="alice")

        assert not cs.is_empty
        assert set(graph.store.triples()) == expected


def test_rollback_to_the_latest_changeset_changes_nothing():
    graph, _, _, third = three_changes()
    history = graph.history

    cs = graph.rollback(third.id, author="alice")

    assert cs.is_empty
    assert graph.history == history


def test_rollback_to_an_unknown_id_is_not_found():
    graph, _, _, _ = three_changes()

    with pytest.raises(ChangesetNotFoundError):
        graph.rollback(uuid.uuid4(), author="alice")


@pytest.mark.parametrize("to", [None, "yesterday"])
def test_rollback_needs_a_changeset_id_or_a_time(to):
    graph, _, _, _ = three_changes()

    with pytest.raises(TypeError, match="changeset id or a datetime"):
        graph.rollback(to, author="alice")


def test_rollback_to_a_time_without_timezone_raises():
    graph, _, _, _ = three_changes()

    with pytest.raises(ValueError, match="timezone"):
        graph.rollback(datetime(2026, 1, 1), author="alice")
