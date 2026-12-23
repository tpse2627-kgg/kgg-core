from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import UTC, datetime, timedelta

import pytest
from rdflib import Literal, URIRef

from kgg_core import (
    Changeset,
    ChangesetNotFoundError,
    InMemoryGraphStore,
    KnowledgeGraph,
    Triple,
    diff,
    replay,
)

T0 = datetime(2026, 11, 1, 10, 0, tzinfo=UTC)
T1 = T0 + timedelta(minutes=10)
T2 = T0 + timedelta(minutes=20)
T3 = T0 + timedelta(minutes=30)

S1 = URIRef("http://example.org/s1")
S2 = URIRef("http://example.org/s2")
P = URIRef("http://example.org/p")
TRIPLE_1 = Triple(S1, P, Literal("one"))
TRIPLE_2 = Triple(S1, P, Literal("two"))
TRIPLE_3 = Triple(S2, P, Literal("three"))


class CustomGraphStore(InMemoryGraphStore):
    pass


def _changeset_at(
    timestamp: datetime,
    added: Iterable[Triple] = (),
    removed: Iterable[Triple] = (),
    author: str = "alice",
) -> Changeset:
    return Changeset(
        id=uuid.uuid4(),
        added=added,
        removed=removed,
        author=author,
        timestamp=timestamp,
    )


def _sample_history() -> list[Changeset]:
    cs1 = _changeset_at(T1, added=[TRIPLE_1, TRIPLE_3], author="alice")
    cs2 = _changeset_at(T2, removed=[TRIPLE_1], added=[TRIPLE_2], author="bob")
    cs3 = _changeset_at(T3, removed=[TRIPLE_3], author="alice")
    return [cs1, cs2, cs3]


def test_replay_empty_history() -> None:
    store = replay([], T1)
    assert isinstance(store, InMemoryGraphStore)
    assert len(store) == 0


def test_replay_timestamp_before_first_changeset() -> None:
    store = replay(_sample_history(), T0)
    assert len(store) == 0


def test_replay_at_exact_changeset_timestamp() -> None:
    store = replay(_sample_history(), T1)
    assert set(store.triples()) == {TRIPLE_1, TRIPLE_3}


def test_replay_between_changesets() -> None:
    store = replay(_sample_history(), T2 + timedelta(minutes=5))
    assert set(store.triples()) == {TRIPLE_2, TRIPLE_3}


def test_replay_at_and_after_last_changeset() -> None:
    history = _sample_history()
    at_last = replay(history, T3)
    after_last = replay(history, T3 + timedelta(hours=2))
    assert set(at_last.triples()) == {TRIPLE_2}
    assert set(after_last.triples()) == {TRIPLE_2}


def test_replay_same_timestamp_preserves_history_order() -> None:
    history = [
        _changeset_at(T1, added=[TRIPLE_1]),
        _changeset_at(T1, removed=[TRIPLE_1]),
    ]
    store = replay(history, T1)
    assert len(store) == 0


def test_replay_out_of_order_timestamps() -> None:
    history = [
        _changeset_at(T0, added=[TRIPLE_1]),
        _changeset_at(T2, removed=[TRIPLE_1], added=[TRIPLE_2]),
        _changeset_at(T1, removed=[TRIPLE_2], added=[TRIPLE_3]),
    ]
    # The last changeset at or before the time is the third one, so all three
    # count. TRIPLE_1 and TRIPLE_3 together never existed.
    store = replay(history, T1 + timedelta(minutes=5))
    assert set(store.triples()) == {TRIPLE_3}


def test_replay_with_equal_timestamps() -> None:
    history = [_changeset_at(T1, added=[TRIPLE_1]), _changeset_at(T1, added=[TRIPLE_3])]

    assert set(replay(history, T1).triples()) == {TRIPLE_1, TRIPLE_3}
    assert len(replay(history, T0)) == 0


def test_replay_at_a_changeset_id() -> None:
    history = _sample_history()

    assert set(replay(history, history[0].id).triples()) == {TRIPLE_1, TRIPLE_3}
    assert set(replay(history, history[1].id).triples()) == {TRIPLE_2, TRIPLE_3}


def test_replay_at_an_unknown_id_is_not_found() -> None:
    with pytest.raises(ChangesetNotFoundError, match="not in the history"):
        replay(_sample_history(), uuid.uuid4())


def test_diff_and_replay_agree_for_a_time_and_an_id() -> None:
    history = [
        _changeset_at(T0, added=[TRIPLE_1]),
        _changeset_at(T2, removed=[TRIPLE_1], added=[TRIPLE_2]),
        _changeset_at(T1, removed=[TRIPLE_2], added=[TRIPLE_3]),
    ]
    at_time = T1 + timedelta(minutes=5)
    at_id = history[2].id

    for at in (at_time, at_id):
        result = diff(history, end=at)
        assert result.added == set(replay(history, at).triples())
        assert result.removed == frozenset()
    assert set(replay(history, at_time).triples()) == set(replay(history, at_id).triples())


def test_replay_works_with_any_graph_store() -> None:
    custom = CustomGraphStore()
    returned = replay(_sample_history(), T2, store=custom)
    assert returned is custom
    assert set(custom.triples()) == {TRIPLE_2, TRIPLE_3}


def test_knowledge_graph_replay_method() -> None:
    kg = KnowledgeGraph(InMemoryGraphStore())
    for cs in _sample_history():
        kg.apply(cs)

    rebuilt = kg.replay(T1)
    assert set(rebuilt.triples()) == {TRIPLE_1, TRIPLE_3}
    assert set(kg.store.triples()) == {TRIPLE_2}


def test_knowledge_graph_replay_rejects_own_store() -> None:
    kg = KnowledgeGraph(InMemoryGraphStore())
    kg.apply(_changeset_at(T1, added=[TRIPLE_1]))
    kg.apply(_changeset_at(T2, removed=[TRIPLE_1]))
    assert len(kg.store) == 0

    with pytest.raises(ValueError, match="live store"):
        kg.replay(T1, store=kg.store)


def test_replay_rejects_non_empty_store() -> None:
    store = InMemoryGraphStore([TRIPLE_1])
    with pytest.raises(ValueError, match="empty"):
        replay(_sample_history(), T3, store=store)


def test_replay_rejects_naive_datetime() -> None:
    naive = datetime(2026, 11, 1, 10, 0)
    with pytest.raises(ValueError, match="timezone-aware"):
        replay(_sample_history(), naive)


def test_replay_rejects_invalid_types() -> None:
    with pytest.raises(TypeError):
        replay(_sample_history(), "2026-11-01T10:00:00Z")  # type: ignore[arg-type]
    with pytest.raises(TypeError):
        replay(_sample_history(), T1, store="not-a-store")  # type: ignore[arg-type]
