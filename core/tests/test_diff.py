import uuid
from datetime import UTC, datetime, timedelta

import pytest

from kgg_core import (
    Changeset,
    ChangesetNotFoundError,
    GraphDiff,
    InMemoryGraphStore,
    KnowledgeGraph,
    diff,
)
from kgg_core.testing import ALICE_AGE, ALICE_KNOWS_BOB, ALICE_NAME, BOB_KNOWS_CAROL

T0 = datetime(2026, 12, 9, 10, 0, tzinfo=UTC)


def make_graph():
    return KnowledgeGraph(InMemoryGraphStore())


def changeset_at(minutes, added=(), removed=()):
    """A changeset with a fixed timestamp, *minutes* after T0."""
    return Changeset(
        id=uuid.uuid4(),
        added=added,
        removed=removed,
        author="alice",
        timestamp=T0 + timedelta(minutes=minutes),
    )


# --- net change -------------------------------------------------------------


def test_empty_history_gives_an_empty_diff():
    result = diff([])

    assert result == GraphDiff(added=frozenset(), removed=frozenset())
    assert result.is_empty


def test_without_start_and_end_the_whole_history_counts():
    graph = make_graph()
    graph.add([ALICE_NAME], author="alice")
    graph.add([ALICE_KNOWS_BOB], author="bob")

    result = graph.diff()

    assert result.added == {ALICE_NAME, ALICE_KNOWS_BOB}
    assert result.removed == frozenset()


def test_add_then_delete_cancels_out():
    graph = make_graph()
    graph.add([ALICE_NAME, ALICE_KNOWS_BOB], author="alice")
    graph.delete([ALICE_KNOWS_BOB], author="alice")

    assert graph.diff().added == {ALICE_NAME}
    assert graph.diff().removed == frozenset()


def test_delete_then_add_cancels_out():
    graph = make_graph()
    start = graph.add([ALICE_NAME], author="alice")
    graph.delete([ALICE_NAME], author="alice")
    graph.add([ALICE_NAME], author="alice")

    assert graph.diff(start=start.id).is_empty


def test_update_removes_the_old_and_adds_the_new_triple():
    graph = make_graph()
    start = graph.add([ALICE_NAME], author="alice")
    graph.update(ALICE_NAME, ALICE_AGE, author="alice")

    result = graph.diff(start=start.id)

    assert result.added == {ALICE_AGE}
    assert result.removed == {ALICE_NAME}


# --- choosing the two states ------------------------------------------------


def test_ids_select_changesets_after_start_up_to_and_including_end():
    graph = make_graph()
    first = graph.add([ALICE_NAME], author="alice")
    graph.add([ALICE_KNOWS_BOB], author="alice")
    third = graph.add([BOB_KNOWS_CAROL], author="alice")
    graph.delete([ALICE_NAME], author="alice")

    result = graph.diff(start=first.id, end=third.id)

    assert result.added == {ALICE_KNOWS_BOB, BOB_KNOWS_CAROL}
    assert result.removed == frozenset()


def test_same_start_and_end_gives_an_empty_diff():
    graph = make_graph()
    cs = graph.add([ALICE_NAME], author="alice")

    assert graph.diff(start=cs.id, end=cs.id).is_empty


def test_timestamps_select_changesets_after_start_up_to_and_including_end():
    history = [
        changeset_at(0, added=[ALICE_NAME]),
        changeset_at(5, added=[ALICE_KNOWS_BOB]),
        changeset_at(10, added=[BOB_KNOWS_CAROL]),
        changeset_at(15, removed=[ALICE_NAME]),
    ]

    result = diff(history, start=T0, end=T0 + timedelta(minutes=10))

    assert result.added == {ALICE_KNOWS_BOB, BOB_KNOWS_CAROL}
    assert result.removed == frozenset()


# --- errors -----------------------------------------------------------------


def test_unknown_id_is_not_found():
    graph = make_graph()
    graph.add([ALICE_NAME], author="alice")
    # Empty changesets are not in the history, so their ids are not found either.
    empty = graph.add([ALICE_NAME], author="alice")

    for missing in (uuid.uuid4(), empty.id):
        with pytest.raises(ChangesetNotFoundError, match="not in the history"):
            graph.diff(start=missing)
        with pytest.raises(KeyError):
            graph.diff(end=missing)


def test_start_after_end_is_rejected():
    graph = make_graph()
    first = graph.add([ALICE_NAME], author="alice")
    second = graph.add([ALICE_KNOWS_BOB], author="alice")

    with pytest.raises(ValueError, match="after end"):
        graph.diff(start=second.id, end=first.id)
    with pytest.raises(ValueError, match="after end"):
        graph.diff(start=T0 + timedelta(minutes=1), end=T0)


def test_start_after_end_is_rejected_for_an_id_and_a_timestamp():
    early = changeset_at(5, added=[ALICE_NAME])
    late = changeset_at(10, added=[ALICE_KNOWS_BOB])
    history = [early, late]

    with pytest.raises(ValueError, match="after end"):
        diff(history, start=late.id, end=T0 + timedelta(minutes=5))
    with pytest.raises(ValueError, match="after end"):
        diff(history, start=T0 + timedelta(minutes=10), end=early.id)
    assert diff(history, start=early.id, end=T0 + timedelta(minutes=10)).added == {ALICE_KNOWS_BOB}


# --- timestamps that tie or go backwards (#63) --------------------------------


def backwards_history():
    """The example from #63: the clock was set back before the third change."""
    return [
        changeset_at(0, added=[ALICE_NAME]),
        changeset_at(10, removed=[ALICE_NAME], added=[ALICE_AGE]),
        changeset_at(5, removed=[ALICE_AGE], added=[ALICE_KNOWS_BOB]),
    ]


def test_timestamps_going_backwards_give_a_state_that_existed():
    result = diff(backwards_history(), end=T0 + timedelta(minutes=7))

    assert result.added == {ALICE_KNOWS_BOB}
    assert result.removed == frozenset()


def test_start_with_timestamps_going_backwards_follows_the_same_rule():
    # The last changeset at or before 10:07 is the third and last one.
    assert diff(backwards_history(), start=T0 + timedelta(minutes=7)).is_empty


def test_equal_timestamps_count_together():
    history = [changeset_at(5, added=[ALICE_NAME]), changeset_at(5, added=[ALICE_KNOWS_BOB])]

    assert diff(history, end=T0 + timedelta(minutes=5)).added == {ALICE_NAME, ALICE_KNOWS_BOB}
    assert diff(history, start=T0 + timedelta(minutes=5)).is_empty


def test_timestamp_without_timezone_is_rejected():
    with pytest.raises(ValueError, match="timezone"):
        diff([], start=datetime(2026, 12, 9, 10, 0))


def test_point_of_another_type_is_rejected():
    with pytest.raises(TypeError, match="changeset id or a datetime"):
        diff([], start=str(uuid.uuid4()))
