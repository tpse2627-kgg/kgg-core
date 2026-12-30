"""Python core of the Knowledge Graph Generator, plain logic without Django."""

from kgg_core.changes import (
    ChangesetExistsError,
    KnowledgeGraph,
    RevertConflictError,
    TripleNotFoundError,
)
from kgg_core.diff import ChangesetNotFoundError, GraphDiff, diff
from kgg_core.history import HistoryEntry, changes_of
from kgg_core.ldes import PageNotFoundError, ldes_page, member_triples
from kgg_core.ldes_reader import LdesReader, graph_from_ldes, read_history
from kgg_core.model import Changeset, Triple
from kgg_core.replay import replay
from kgg_core.store import GraphStore, InMemoryGraphStore
from kgg_core.validation import Violation, validate

__all__ = [
    "Changeset",
    "ChangesetExistsError",
    "ChangesetNotFoundError",
    "GraphDiff",
    "GraphStore",
    "HistoryEntry",
    "InMemoryGraphStore",
    "KnowledgeGraph",
    "LdesReader",
    "PageNotFoundError",
    "RevertConflictError",
    "Triple",
    "TripleNotFoundError",
    "Violation",
    "changes_of",
    "diff",
    "graph_from_ldes",
    "health",
    "ldes_page",
    "member_triples",
    "read_history",
    "replay",
    "validate",
]


def health() -> str:
    return "ok"
