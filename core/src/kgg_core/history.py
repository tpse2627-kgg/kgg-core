"""Which changesets touched a triple or a subject.

:func:`changes_of` reads a changeset history, as :attr:`KnowledgeGraph.history
<kgg_core.changes.KnowledgeGraph.history>` gives it, and lists every changeset
that added or removed the given triple, or a triple with the given subject.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import datetime
from typing import Literal

from rdflib import URIRef

from kgg_core.model import Changeset, Triple
from kgg_core.store import check_pattern

__all__ = ["HistoryEntry", "Operation", "changes_of"]

Operation = Literal["added", "removed", "updated"]
"""What a changeset did: added, removed, or both (an update of a subject)."""


@dataclass(frozen=True)
class HistoryEntry:
    """One changeset that touched a triple or subject.

    Attributes:
        changeset_id: Id of the changeset.
        timestamp: When the changeset was made, timezone-aware UTC.
        author: Who made the changeset.
        operation: ``"added"`` or ``"removed"``, or ``"updated"`` if the
            changeset removed and added triples of the subject.
    """

    changeset_id: uuid.UUID
    timestamp: datetime
    author: str
    operation: Operation


def changes_of(history: Iterable[Changeset], target: Triple | URIRef) -> list[HistoryEntry]:
    """Return the changesets in *history* that touched *target*, in history order.

    The entries keep the order of *history*, the order in which the
    changesets were applied; they are not sorted by timestamp.

    A :class:`~kgg_core.model.Triple` matches only itself. A subject
    (:class:`~rdflib.URIRef`) matches every triple with it as subject, not
    triples that have it as object. A single triple is never ``"updated"``,
    since a changeset cannot add and remove the same triple.

    Args:
        history: Applied changesets, oldest first, as ``KnowledgeGraph.history``.
        target: The triple or the subject to look for.

    Raises:
        TypeError: if *target* is not a Triple or a URIRef.
        ValueError: if the subject is not a valid absolute IRI, as in
            ``GraphStore.triples()``.
    """
    if isinstance(target, URIRef):
        check_pattern(target, None, None)
    elif not isinstance(target, Triple):
        raise TypeError(f"target must be a Triple or a URIRef, got {type(target).__name__}")
    entries = []
    for changeset in history:
        added = _touches(changeset.added, target)
        removed = _touches(changeset.removed, target)
        if added and removed:
            operation: Operation = "updated"
        elif added:
            operation = "added"
        elif removed:
            operation = "removed"
        else:
            continue
        entries.append(HistoryEntry(changeset.id, changeset.timestamp, changeset.author, operation))
    return entries


def _touches(triples: frozenset[Triple], target: Triple | URIRef) -> bool:
    if isinstance(target, Triple):
        return target in triples
    return any(triple.subject == target for triple in triples)
