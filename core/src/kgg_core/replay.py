"""Rebuild a graph state at a given point in time from its changeset history.

:func:`replay` reads a changeset history, as :attr:`KnowledgeGraph.history
<kgg_core.changes.KnowledgeGraph.history>` gives it, and applies every
changeset up to and including a given point to a :class:`GraphStore`.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from datetime import datetime

from kgg_core.diff import position
from kgg_core.model import Changeset
from kgg_core.store import GraphStore, InMemoryGraphStore

__all__ = ["replay"]


def replay(
    history: Iterable[Changeset],
    at: uuid.UUID | datetime,
    store: GraphStore | None = None,
) -> GraphStore:
    """Rebuild the graph at *at* by replaying *history* into *store*.

    *at* is a changeset id or a timestamp. It is turned into a position in
    *history* (see :func:`~kgg_core.diff.position`), and every changeset up
    to and including that position is applied, in history order. So the
    result is a state that really existed, even if timestamps tie or go
    backwards, and it is the same state :func:`~kgg_core.diff.diff` uses.
    When *store* is ``None``, a fresh :class:`~kgg_core.store.InMemoryGraphStore`
    is created and returned; otherwise *store* is populated in place and
    returned so callers can pass any :class:`~kgg_core.store.GraphStore`
    implementation.

    Args:
        history: Applied changesets, oldest first, as ``KnowledgeGraph.history``.
        at: The state to rebuild: a changeset id or a timezone-aware :class:`datetime`.
        store: Empty :class:`~kgg_core.store.GraphStore` to populate, or ``None``
            to use a new :class:`~kgg_core.store.InMemoryGraphStore`.

    Returns:
        The populated :class:`~kgg_core.store.GraphStore`.

    Raises:
        ChangesetNotFoundError: a :class:`KeyError`, if *at* is an id that is
            not in *history*.
        TypeError: if *at* is not an id or a :class:`datetime`, or *store* is
            neither ``None`` nor a :class:`~kgg_core.store.GraphStore`.
        ValueError: if *at* has no timezone, or *store* is not empty.
    """
    if not isinstance(at, uuid.UUID | datetime):
        raise TypeError(f"at must be a changeset id or a datetime, got {type(at).__name__}")
    changesets = list(history)
    end = position(changesets, at)

    if store is None:
        target: GraphStore = InMemoryGraphStore()
    elif isinstance(store, GraphStore):
        if len(store) > 0:
            raise ValueError("store must be empty before replaying changesets")
        target = store
    else:
        raise TypeError(f"store must be a GraphStore or None, got {type(store).__name__}")

    for changeset in changesets[: end + 1]:
        target.apply(changeset)

    return target
