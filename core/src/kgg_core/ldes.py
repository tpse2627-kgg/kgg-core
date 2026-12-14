"""The changeset history as a Linked Data Event Stream (LDES), one page at a time.

:func:`ldes_page` turns one page of a changeset history, as
:attr:`KnowledgeGraph.history <kgg_core.changes.KnowledgeGraph.history>` gives
it, into an RDF graph: the stream head, the members of the page and a link to
the next page. Each member is one changeset, described with the Talis
changeset vocabulary, so it carries only the triples that changed.

Members are ordered by their position in the history (``schema:position``,
from 1), not by timestamp, because timestamps can run backwards. The head
therefore names only ``ldes:sequencePath``, no ``ldes:timestampPath``, and no
``ldes:versionOfPath``, since a member is a diff and not a full version.

Page *n* holds the positions ``(n - 1) * page_size + 1`` to ``n * page_size``.
A full page links to page *n + 1* at once, even while that page is still
empty, so a full page never changes again and can be cached. It is marked
``ldes:immutable true``, the last page is not. ``page_size``
must therefore stay the same once clients read the stream.

See ``docs/decisions/0004-ldes-event-stream.md`` for the reasoning.
"""

from __future__ import annotations

from collections.abc import Sequence

from rdflib import RDF, XSD, BNode, Graph, Literal, Namespace, URIRef
from rdflib.namespace import SDO

from kgg_core.model import Changeset, _check_iri

__all__ = ["PageNotFoundError", "ldes_page"]

LDES = Namespace("https://w3id.org/ldes#")
TREE = Namespace("https://w3id.org/tree#")
CS = Namespace("http://purl.org/vocab/changeset/schema#")


class PageNotFoundError(KeyError):
    """The page is past the last page of the stream. ``str(e)`` is the plain message."""

    def __str__(self) -> str:
        return str(self.args[0])


def ldes_page(
    history: Sequence[Changeset],
    page: int,
    *,
    stream_iri: URIRef,
    graph_iri: URIRef,
    page_size: int = 100,
) -> Graph:
    """Return page *page* of the LDES stream built from *history*.

    The page is ``<stream_iri>?page=<page>``. Only the changesets of this page
    are read, so the cost depends on *page_size*, not on the length of
    *history*. The last page has 0 to ``page_size - 1`` members; an empty
    history gives an empty page 1.

    Args:
        history: Applied changesets, oldest first, as ``KnowledgeGraph.history``.
        page: Number of the page, from 1.
        stream_iri: IRI of the stream, without ``?`` or ``#``.
        graph_iri: IRI of the graph the changesets belong to, the
            ``cs:subjectOfChange`` of every member.
        page_size: Members per page. Changing it moves the page boundaries.

    Raises:
        TypeError: if *stream_iri* or *graph_iri* is not a :class:`~rdflib.URIRef`.
        ValueError: if *stream_iri* or *graph_iri* is not a valid absolute IRI,
            *stream_iri* contains ``?`` or ``#``, or *page* or *page_size* is
            less than 1.
        PageNotFoundError: a :class:`KeyError`, if *page* is past the last page.
    """
    _check_iri(stream_iri, "stream_iri")
    _check_iri(graph_iri, "graph_iri")
    if "?" in stream_iri or "#" in stream_iri:
        raise ValueError(f"stream_iri must not contain '?' or '#': {str(stream_iri)!r}")
    if page < 1:
        raise ValueError(f"page must be at least 1, got {page}")
    if page_size < 1:
        raise ValueError(f"page_size must be at least 1, got {page_size}")
    last = len(history) // page_size + 1
    if page > last:
        raise PageNotFoundError(f"page {page} does not exist, the last page is {last}")

    g = Graph()
    g.bind("ldes", LDES)
    g.bind("tree", TREE)
    g.bind("cs", CS)
    g.bind("schema", SDO)

    view = _page_iri(stream_iri, page)
    g.add((stream_iri, RDF.type, LDES.EventStream))
    g.add((stream_iri, LDES.sequencePath, SDO.position))
    g.add((stream_iri, TREE.view, view))
    g.add((view, RDF.type, TREE.Node))

    start = (page - 1) * page_size
    end = start + page_size
    # Slicing reads only this page, without copying the whole history. The
    # history is read only once: a write from another request between two
    # reads could otherwise mark a page with too few members as full.
    changesets = history[start:end]
    for position, changeset in enumerate(changesets, start=start + 1):
        member = URIRef(f"urn:uuid:{changeset.id}")
        g.add((stream_iri, TREE.member, member))
        _add_member(g, member, changeset, position, graph_iri)

    if len(changesets) == page_size:
        # Clients check this before the Cache-Control header.
        g.add((view, LDES.immutable, Literal(True)))
        relation = BNode()
        g.add((view, TREE.relation, relation))
        g.add((relation, RDF.type, TREE.GreaterThanOrEqualToRelation))
        g.add((relation, TREE.node, _page_iri(stream_iri, page + 1)))
        g.add((relation, TREE.path, SDO.position))
        g.add((relation, TREE.value, Literal(end + 1, datatype=XSD.integer)))
    return g


def _page_iri(stream_iri: URIRef, page: int) -> URIRef:
    return URIRef(f"{stream_iri}?page={page}")


def _add_member(
    g: Graph, member: URIRef, changeset: Changeset, position: int, graph_iri: URIRef
) -> None:
    g.add((member, RDF.type, CS.ChangeSet))
    g.add((member, CS.subjectOfChange, graph_iri))
    g.add((member, SDO.position, Literal(position, datatype=XSD.integer)))
    g.add((member, CS.createdDate, Literal(changeset.timestamp, datatype=XSD.dateTime)))
    g.add((member, CS.creatorName, Literal(changeset.author)))
    for link, triples in ((CS.addition, changeset.added), (CS.removal, changeset.removed)):
        for triple in triples:
            # A new blank node per member: a client reads each blank node only
            # once, so a node shared by two members would lose the triple.
            statement = BNode()
            g.add((member, link, statement))
            g.add((statement, RDF.type, RDF.Statement))
            g.add((statement, RDF.subject, triple.subject))
            g.add((statement, RDF.predicate, triple.predicate))
            g.add((statement, RDF.object, triple.object))
