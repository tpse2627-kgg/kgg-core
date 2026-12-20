"""What changed in a graph between two points of its history.

:func:`diff` reads a changeset history, as :attr:`KnowledgeGraph.history
<kgg_core.changes.KnowledgeGraph.history>` gives it, and returns the net
change between two points: triples added and then removed again in between
cancel out, and so do triples removed and then added again.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime

from kgg_core.model import Changeset, Triple

__all__ = ["ChangesetNotFoundError", "GraphDiff", "Point", "diff", "position"]

Point = uuid.UUID | datetime | None
"""A point in the history: a changeset id, a timestamp, or ``None`` for an open end."""


class ChangesetNotFoundError(KeyError):
    """The changeset id is not in the history. ``str(e)`` is the plain message."""

    def __str__(self) -> str:
        return str(self.args[0])


@dataclass(frozen=True)
class GraphDiff:
    """The net change between two graph states.

    Attributes:
        added: Triples in the later state that were not in the earlier one.
        removed: Triples in the earlier state that are not in the later one.
    """

    added: frozenset[Triple]
    removed: frozenset[Triple]

    @property
    def is_empty(self) -> bool:
        """True if both states hold the same triples."""
        return not self.added and not self.removed


def diff(history: Sequence[Changeset], start: Point = None, end: Point = None) -> GraphDiff:
    """Return what changed in *history* after *start*, up to and including *end*.

    A changeset id stands for the graph state right after that changeset was
    applied; a timestamp for the state at that time. ``start=None`` means the
    empty graph before the first changeset, ``end=None`` the current state.
    Both points are turned into positions in *history* first, see
    :func:`position`, so both states really existed even if timestamps tie or
    go backwards.

    Args:
        history: Applied changesets, oldest first, as ``KnowledgeGraph.history``.
        start: The earlier state: a changeset id, a timezone-aware datetime or None.
        end: The later state: a changeset id, a timezone-aware datetime or None.

    Raises:
        ChangesetNotFoundError: a :class:`KeyError`, if an id is not in *history*.
            Empty changesets are not in the history, so their ids are not found.
        ValueError: if a timestamp has no timezone, or *start* comes after *end*.
        TypeError: if *start* or *end* is not an id, a datetime or None.
    """
    start_index = -1 if start is None else position(history, start)
    end_index = len(history) - 1 if end is None else position(history, end)
    later_time = isinstance(start, datetime) and isinstance(end, datetime) and start > end
    if later_time or start_index > end_index:
        raise ValueError("start comes after end")

    added: set[Triple] = set()
    removed: set[Triple] = set()
    for changeset in history[start_index + 1 : end_index + 1]:
        # The history holds effective changesets: a removed triple was in the
        # graph and an added one was not, so a remove undoes an earlier add and
        # an add undoes an earlier remove.
        for triple in changeset.removed:
            if triple in added:
                added.remove(triple)
            else:
                removed.add(triple)
        for triple in changeset.added:
            if triple in removed:
                removed.remove(triple)
            else:
                added.add(triple)
    return GraphDiff(added=frozenset(added), removed=frozenset(removed))


def position(history: Sequence[Changeset], point: uuid.UUID | datetime) -> int:
    """Return the position in *history* of the graph state that *point* stands for.

    A changeset id stands for the state right after that changeset. A timestamp
    stands for the state after the last changeset with ``timestamp <= point``,
    including all changesets before it, whatever their timestamps. So the state
    really existed, even if timestamps tie or go backwards (two writers at once,
    a clock set back, an import with old timestamps). ``-1`` is the empty graph
    before the first changeset.

    Raises:
        ChangesetNotFoundError: a :class:`KeyError`, if an id is not in *history*.
        ValueError: if a timestamp has no timezone.
        TypeError: if *point* is not an id or a datetime.
    """
    if isinstance(point, uuid.UUID):
        for index, changeset in enumerate(history):
            if changeset.id == point:
                return index
        raise ChangesetNotFoundError(f"changeset {point} is not in the history")
    if isinstance(point, datetime):
        if point.tzinfo is None or point.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        found = -1
        for index, changeset in enumerate(history):
            if changeset.timestamp <= point:
                found = index
        return found
    raise TypeError(f"expected a changeset id, a datetime or None, got {type(point).__name__}")
