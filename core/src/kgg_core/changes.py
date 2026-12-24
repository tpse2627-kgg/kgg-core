"""Writes to a knowledge graph: every add, update and delete is a changeset.

:class:`KnowledgeGraph` wraps a :class:`~kgg_core.store.GraphStore`. Each write
becomes one :class:`~kgg_core.model.Changeset`, is applied to the store, and
what actually changed is appended to an ordered history. The history is what
the LDES stream is built from later.

See ``docs/decisions/0003-changesets-and-history.md`` for the reasoning.
"""

from __future__ import annotations

import threading
import uuid
from collections.abc import Iterable
from datetime import datetime

from rdflib import Graph, URIRef

from kgg_core.diff import GraphDiff, Point, diff
from kgg_core.history import HistoryEntry, changes_of
from kgg_core.ldes import ldes_page
from kgg_core.model import Changeset, Triple
from kgg_core.replay import replay
from kgg_core.store import GraphStore, as_triples

__all__ = ["ChangesetExistsError", "KnowledgeGraph", "TripleNotFoundError"]


class TripleNotFoundError(KeyError):
    """The triple to update is not in the graph. ``str(e)`` is the plain message."""

    def __str__(self) -> str:
        return str(self.args[0])


class ChangesetExistsError(ValueError):
    """A changeset with this id was applied before. Nothing was changed.

    A :class:`ValueError`, so code that catches that keeps working.

    Attributes:
        changeset: The effective changeset stored under this id, possibly
            empty. It only has the triples that really changed back then, so
            a repeat with other content still gets this one.
    """

    def __init__(self, changeset: Changeset) -> None:
        super().__init__(f"changeset {changeset.id} is already in the history")
        self.changeset = changeset


class KnowledgeGraph:
    """A graph store plus the ordered history of changesets applied to it.

    All writes go through :meth:`apply` (or :meth:`add`, :meth:`update` and
    :meth:`delete`, which build the changeset for you). Each of them returns
    the *effective* changeset: only the triples that really changed, with the
    id, author, timestamp and source of the write. Effective changesets that
    are empty change nothing and are not added to the history, but their id is
    remembered: a changeset id can be applied only once. Applying a known id
    again raises :class:`ChangesetExistsError` with the stored changeset, so a
    client can safely repeat a write whose answer it lost.

    Write only through this class, not through ``store.add``/``store.remove``,
    or the history misses those changes.

    Writes from several threads run one after the other, so the history has the
    order in which they were applied. This holds within one process only.

    Attributes:
        store: The store holding the current triples. Read from it freely.
    """

    def __init__(self, store: GraphStore, history: Iterable[Changeset] = ()) -> None:
        """Wrap *store*, optionally continuing a *history* loaded from storage.

        Pass every stored changeset, empty ones included: they stay out of
        :attr:`history` but keep their id from being applied again.

        Raises:
            ValueError: if two changesets in *history* have the same id.
        """
        self.store = store
        stored = list(history)
        # shortcut: the whole history stays in RAM and grows with every write,
        # page it from storage when graphs get large.
        self._history = [cs for cs in stored if not cs.is_empty]
        # Every stored changeset by id, empty ones included, so a repeat can get
        # back what was stored, even after a restart.
        self._by_id = {cs.id: cs for cs in stored}
        if len(self._by_id) != len(stored):
            raise ValueError("history contains the same changeset id twice")
        # Reentrant, because add(), delete() and update() hold it while they call
        # apply(). They also create the changeset under it, so timestamps do not run
        # backwards between parallel writes.
        self._lock = threading.RLock()

    @property
    def history(self) -> tuple[Changeset, ...]:
        """The applied changesets, oldest first, as a read-only tuple."""
        return tuple(self._history)

    def diff(self, start: Point = None, end: Point = None) -> GraphDiff:
        """Return the net change after *start*, up to and including *end*.

        Each point is a changeset id, a timezone-aware datetime or None; see
        :func:`kgg_core.diff.diff` for what they mean and what it raises.
        """
        return diff(self._history, start, end)

    def changes_of(self, target: Triple | URIRef) -> list[HistoryEntry]:
        """Return the changesets that touched a triple or subject, in history order.

        See :func:`kgg_core.history.changes_of` for what matches and what it raises.
        """
        return changes_of(self._history, target)

    def ldes_page(
        self, page: int, *, stream_iri: URIRef, graph_iri: URIRef, page_size: int = 100
    ) -> Graph:
        """Return page *page* of the LDES stream of this graph's history.

        See :func:`kgg_core.ldes.ldes_page` for the page layout and what it raises.
        """
        return ldes_page(
            self._history, page, stream_iri=stream_iri, graph_iri=graph_iri, page_size=page_size
        )

    def replay(self, at: uuid.UUID | datetime, store: GraphStore | None = None) -> GraphStore:
        """Rebuild the graph at *at*, a changeset id or a time, by replaying this graph's history.

        See :func:`kgg_core.replay.replay` for details and what it raises.

        Raises:
            ValueError: if *store* is this graph's own :attr:`store`.
        """
        if store is self.store:
            raise ValueError("cannot replay into the graph's own live store")
        return replay(self._history, at, store=store)

    def apply(self, changeset: Changeset) -> Changeset:
        """Apply *changeset*, record it unless nothing changed, and return what changed.

        Raises:
            ChangesetExistsError: a :class:`ValueError`, if a changeset with the
                same id was applied before, even one that changed nothing. The
                store is not touched.
        """
        with self._lock:
            self._check_new(changeset.id)
            # If the store fails, nothing is remembered here either. A store on disk
            # writes the changeset to its history in the same transaction.
            effective = self.store.apply(changeset)
            self._by_id[effective.id] = effective
            if not effective.is_empty:
                self._history.append(effective)
            return effective

    def _check_new(self, id: uuid.UUID) -> None:
        """Raise :class:`ChangesetExistsError` if *id* was applied before."""
        if id in self._by_id:
            raise ChangesetExistsError(self._by_id[id])

    def add(
        self,
        triples: Iterable[Triple],
        *,
        author: str,
        source: str | None = None,
        id: uuid.UUID | None = None,
    ) -> Changeset:
        """Add *triples* as one changeset. Triples already in the graph drop out.

        Pass *id* to make the write safe to repeat, see :meth:`apply`.
        """
        with self._lock:
            return self.apply(Changeset.create(added=triples, author=author, source=source, id=id))

    def delete(
        self,
        triples: Iterable[Triple],
        *,
        author: str,
        source: str | None = None,
        id: uuid.UUID | None = None,
    ) -> Changeset:
        """Delete *triples* as one changeset. Triples not in the graph drop out.

        Pass *id* to make the write safe to repeat, see :meth:`apply`.
        """
        with self._lock:
            return self.apply(
                Changeset.create(removed=triples, author=author, source=source, id=id)
            )

    def update(
        self,
        old: Triple,
        new: Triple,
        *,
        author: str,
        source: str | None = None,
        id: uuid.UUID | None = None,
    ) -> Changeset:
        """Replace *old* with *new* as one changeset.

        Updating a triple to itself changes nothing. If *new* is already in the
        graph, only *old* is removed. Pass *id* to make the write safe to
        repeat, see :meth:`apply`.

        Raises:
            TypeError: if *old* or *new* is not a :class:`Triple`.
            TripleNotFoundError: a :class:`KeyError`, if *old* is not in the
                graph, so an update never turns into a plain add.
            ChangesetExistsError: if *id* was applied before. This is checked
                first, because a repeated update finds *old* already gone.
        """
        as_triples([old, new])
        with self._lock:
            if id is not None:
                self._check_new(id)
            if old not in self.store:
                raise TripleNotFoundError(f"triple to update is not in the graph: {old.n3()}")
            if old == new:
                return self.apply(Changeset.create(author=author, source=source, id=id))
            return self.apply(
                Changeset.create(removed=[old], added=[new], author=author, source=source, id=id)
            )
