"""Rebuild a graph state at a given point in time from its changeset history.

:func:`replay` reads a changeset history, as :attr:`KnowledgeGraph.history
<kgg_core.changes.KnowledgeGraph.history>` gives it, and applies every
changeset up to and including a given timestamp to a :class:`GraphStore`.
"""

from __future__ import annotations

from collections.abc import Iterable
from datetime import datetime

from kgg_core.model import Changeset
from kgg_core.store import GraphStore, InMemoryGraphStore

__all__ = ["replay"]


def replay(
    history: Iterable[Changeset],
    at: datetime,
    store: GraphStore | None = None,
) -> GraphStore:
    """Rebuild the graph at timestamp *at* by replaying *history* into *store*.

    Applies every changeset in *history* whose timestamp is less than or equal
    to *at* (``changeset.timestamp <= at``), preserving the order of *history*
    rather than sorting by timestamp (so ties and out-of-order timestamps follow
    history order, matching :func:`~kgg_core.diff.diff`). When *store* is
    ``None``, a fresh :class:`~kgg_core.store.InMemoryGraphStore` is created and
    returned; otherwise *store* is populated in place and returned so callers
    can pass any :class:`~kgg_core.store.GraphStore` implementation.

    Args:
        history: Applied changesets, oldest first, as ``KnowledgeGraph.history``.
        at: Point in time to reconstruct, as a timezone-aware :class:`datetime`.
        store: Empty :class:`~kgg_core.store.GraphStore` to populate, or ``None``
            to use a new :class:`~kgg_core.store.InMemoryGraphStore`.

    Returns:
        The populated :class:`~kgg_core.store.GraphStore`.

    Raises:
        TypeError: if *at* is not a :class:`datetime`, or *store* is neither
            ``None`` nor a :class:`~kgg_core.store.GraphStore`.
        ValueError: if *at* has no timezone, or *store* is not empty.
    """
    if not isinstance(at, datetime):
        raise TypeError(f"at must be a datetime, got {type(at).__name__}")
    if at.tzinfo is None or at.utcoffset() is None:
        raise ValueError("timestamp must be timezone-aware")

    if store is None:
        target: GraphStore = InMemoryGraphStore()
    elif isinstance(store, GraphStore):
        if len(store) > 0:
            raise ValueError("store must be empty before replaying changesets")
        target = store
    else:
        raise TypeError(f"store must be a GraphStore or None, got {type(store).__name__}")

    for changeset in history:
        if changeset.timestamp <= at:
            target.apply(changeset)

    return target
