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

__all__ = ["ChangesetNotFoundError", "GraphDiff", "Point", "diff"]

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
    Ids select by position in *history*, timestamps by changeset timestamp.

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
    positions = {cs.id: index for index, cs in enumerate(history)}
    start_index = _position(start, positions)
    end_index = _position(end, positions)
    _check_order(history, start, end, start_index, end_index)

    added: set[Triple] = set()
    removed: set[Triple] = set()
    for index, changeset in enumerate(history):
        if not (
            _after(index, changeset, start, start_index)
            and _up_to(index, changeset, end, end_index)
        ):
            continue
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


def _position(point: Point, positions: dict[uuid.UUID, int]) -> int | None:
    """Return the history index of a changeset id, or None for a timestamp or None."""
    if point is None:
        return None
    if isinstance(point, uuid.UUID):
        if point not in positions:
            raise ChangesetNotFoundError(f"changeset {point} is not in the history")
        return positions[point]
    if isinstance(point, datetime):
        if point.tzinfo is None or point.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")
        return None
    raise TypeError(f"expected a changeset id, a datetime or None, got {type(point).__name__}")


def _check_order(
    history: Sequence[Changeset],
    start: Point,
    end: Point,
    start_index: int | None,
    end_index: int | None,
) -> None:
    """Raise ValueError if *start* comes after *end*."""
    if start_index is not None and end_index is not None:
        # Two ids: compare positions, since timestamps can tie or go backwards.
        if start_index > end_index:
            raise ValueError("start comes after end in the history")
        return
    # A timestamp on at least one side: compare times, using the timestamp
    # of the changeset for an id.
    start_time = history[start_index].timestamp if start_index is not None else start
    end_time = history[end_index].timestamp if end_index is not None else end
    both_times = isinstance(start_time, datetime) and isinstance(end_time, datetime)
    if both_times and start_time > end_time:
        raise ValueError("start is later than end")


def _after(index: int, changeset: Changeset, start: Point, start_index: int | None) -> bool:
    """True if *changeset* comes after the *start* state."""
    if start_index is not None:
        return index > start_index
    if isinstance(start, datetime):
        return changeset.timestamp > start
    return True


def _up_to(index: int, changeset: Changeset, end: Point, end_index: int | None) -> bool:
    """True if *changeset* belongs to the *end* state."""
    if end_index is not None:
        return index <= end_index
    if isinstance(end, datetime):
        return changeset.timestamp <= end
    return True
