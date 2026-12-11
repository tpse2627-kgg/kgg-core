"""Python core of the Knowledge Graph Generator, plain logic without Django."""

from kgg_core.changes import KnowledgeGraph, TripleNotFoundError
from kgg_core.diff import ChangesetNotFoundError, GraphDiff, diff
from kgg_core.history import HistoryEntry, changes_of
from kgg_core.model import Changeset, Triple
from kgg_core.store import GraphStore, InMemoryGraphStore

__all__ = [
    "Changeset",
    "ChangesetNotFoundError",
    "GraphDiff",
    "GraphStore",
    "HistoryEntry",
    "InMemoryGraphStore",
    "KnowledgeGraph",
    "Triple",
    "TripleNotFoundError",
    "changes_of",
    "diff",
    "health",
]


def health() -> str:
    return "ok"
