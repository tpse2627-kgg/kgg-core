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

from kgg_core.diff import GraphDiff, Point, diff, position
from kgg_core.history import HistoryEntry, changes_of
from kgg_core.ldes import ldes_page
from kgg_core.model import Changeset, Triple
from kgg_core.replay import replay
from kgg_core.store import GraphStore, as_triples

__all__ = ["ChangesetExistsError", "KnowledgeGraph", "RevertConflictError", "TripleNotFoundError"]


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


class RevertConflictError(ValueError):
    """A changeset cannot be reverted, because later changes touched its triples.

    Attributes:
        triples: The triples that block the revert: added by the changeset but
            gone since, or removed by it but back since.
    """

    def __init__(self, message: str, triples: Iterable[Triple]) -> None:
        super().__init__(message)
        self.triples = frozenset(triples)


class KnowledgeGraph:
    """A graph store plus the ordered history of changesets applied to it.

    All writes go through :meth:`apply` (or :meth:`add`, :meth:`update`,
    :meth:`delete`, :meth:`revert` and :meth:`rollback`, which build the
    changeset for you). Each of them returns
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

    def revert(
        self, changeset_id: uuid.UUID, *, author: str, source: str | None = None
    ) -> Changeset:
        """Undo one changeset with a new changeset that does the opposite.

        The new changeset removes what the old one added and adds back what it
        removed. The old changeset stays in the history.

        A revert is all or nothing: if a later change removed a triple the
        changeset added, or added back a triple it removed, nothing changes.

        Raises:
            TypeError: if *changeset_id* is not a UUID.
            ChangesetNotFoundError: a :class:`KeyError`, if no changeset in the
                history has this id.
            RevertConflictError: a :class:`ValueError`, if later changes touched
                the changeset's triples; it names them.
        """
        if not isinstance(changeset_id, uuid.UUID):
            raise TypeError(f"changeset_id must be a UUID, got {type(changeset_id).__name__}")
        with self._lock:
            original = self._history[position(self._history, changeset_id)]
            gone = {t for t in original.added if t not in self.store}
            back = {t for t in original.removed if t in self.store}
            if gone or back:
                listed = ", ".join(sorted(t.n3() for t in gone | back))
                raise RevertConflictError(
                    f"cannot revert changeset {changeset_id}, later changes touched: {listed}",
                    gone | back,
                )
            return self.apply(
                Changeset.create(
                    added=original.removed, removed=original.added, author=author, source=source
                )
            )

    def rollback(
        self, to: uuid.UUID | datetime, *, author: str, source: str | None = None
    ) -> Changeset:
        """Bring the graph back to its state at *to* with one new changeset.

        *to* is a changeset id or a timezone-aware datetime and means the same
        as in :meth:`replay`. The new changeset undoes everything that changed
        after *to*; the changesets after *to* stay in the history. If nothing
        changed since, nothing is recorded.

        Raises:
            TypeError: if *to* is neither a UUID nor a datetime.
            ValueError: if *to* is a datetime without a timezone.
            ChangesetNotFoundError: a :class:`KeyError`, if no changeset in the
                history has this id.
        """
        # diff() also takes None, for the empty graph; a rollback needs a real point.
        if not isinstance(to, (uuid.UUID, datetime)):
            raise TypeError(f"to must be a changeset id or a datetime, got {type(to).__name__}")
        with self._lock:
            since = diff(self._history, start=to)
            return self.apply(
                Changeset.create(
                    added=since.removed, removed=since.added, author=author, source=source
                )
            )
