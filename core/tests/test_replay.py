from __future__ import annotations

import uuid
from collections.abc import Iterable, Iterator
from datetime import UTC, datetime, timedelta

import pytest
from rdflib import Literal, URIRef

from kgg_core import Changeset, GraphStore, InMemoryGraphStore, KnowledgeGraph, Triple, replay
from kgg_core.model import Object
from kgg_core.store import as_triples, check_pattern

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


class CustomGraphStore(GraphStore):
    def __init__(self) -> None:
        self._items: list[Triple] = []

    def add(self, triples: Iterable[Triple]) -> int:
        added = 0
        for triple in as_triples(triples):
            if triple not in self._items:
                self._items.append(triple)
                added += 1
        return added

    def remove(self, triples: Iterable[Triple]) -> int:
        removed = 0
        for triple in as_triples(triples):
            if triple in self._items:
                self._items.remove(triple)
                removed += 1
        return removed

    def triples(
        self,
        subject: URIRef | None = None,
        predicate: URIRef | None = None,
        object: Object | None = None,
    ) -> Iterator[Triple]:
        subject, predicate, object = check_pattern(subject, predicate, object)
        return iter(
            [
                t
                for t in list(self._items)
                if (subject is None or t.subject == subject)
                and (predicate is None or t.predicate == predicate)
                and (object is None or t.object == object)
            ]
        )

    def __contains__(self, triple: object) -> bool:
        return isinstance(triple, Triple) and triple in self._items

    def __len__(self) -> int:
        return len(self._items)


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
