"""Rebuild the current graph from its LDES stream, the way back from :mod:`kgg_core.ldes`.

:func:`graph_from_ldes` reads a whole stream and returns the graph.
:class:`LdesReader` does the same and can then continue with what is new. Both
use only the pages of the stream, never our own history. :func:`read_history`
reads the history that a store keeps in the same form.

The caller passes a function that loads one page, so the core needs no HTTP
library. The pages are read with pyoxigraph, because rdflib fails on IRIs with
a non-breaking space.

See ``docs/decisions/0004-ldes-event-stream.md`` for the reasoning.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from contextlib import closing, nullcontext
from datetime import datetime
from typing import IO

import pyoxigraph as ox
from rdflib import RDF, Literal, URIRef
from rdflib.namespace import DCTERMS, SDO

from kgg_core.ldes import CS, LDES, TREE
from kgg_core.model import Changeset, Triple
from kgg_core.store import GraphStore, InMemoryGraphStore

__all__ = ["LdesReader", "graph_from_ldes", "read_history"]

FetchPage = Callable[[str], bytes | str | IO[bytes]]
"""Loads the page with the given address and returns it as N-Triples."""


def graph_from_ldes(fetch: FetchPage, page: str) -> GraphStore:
    """Return the current graph of the stream that starts at *page*.

    Takes the same arguments and raises the same errors as :class:`LdesReader`.
    """
    reader = LdesReader(fetch, page)
    reader.update()
    return reader.store


def read_history(graph: ox.Dataset) -> list[Changeset]:
    """Return the history a store wrote with :func:`~kgg_core.ldes.member_triples`.

    The members of the stream come first, in the order of ``schema:position``,
    then the empty changesets. ``KnowledgeGraph`` takes the list as its history.

    Raises:
        ValueError: if a position is missing or exists twice, a changeset is
            incomplete or has changes but is not a member of the stream, or a
            statement belongs to no member.
    """
    members = _read_members(graph)
    members.sort(key=lambda member: member[0])
    _check_positions([position for position, _ in members], 0)
    history = [changeset for _, changeset in members]

    listed = {changeset.id for changeset in history}
    empty = [
        _read_changeset(graph, node)
        for node in _of_type(graph, CS.ChangeSet)
        if uuid.UUID(node.value) not in listed
    ]
    for changeset in empty:
        if not changeset.is_empty:
            raise ValueError(f"changeset {changeset.id} has changes but is not a member")
    _check_statements(graph)
    return history + sorted(empty, key=lambda changeset: (changeset.timestamp, changeset.id))


class LdesReader:
    """Builds a graph from an LDES stream and keeps it up to date.

    Attributes:
        store: The graph as of the last :meth:`update`.
        position: ``schema:position`` of the last applied member, 0 at the start.
    """

    def __init__(self, fetch: FetchPage, page: str) -> None:
        """Create a reader with an empty graph; nothing is loaded yet.

        Args:
            fetch: Gets the address of a page and returns its N-Triples, as
                ``bytes``, ``str`` or an open binary file, which is closed
                after reading. The address of every next page comes from the
                stream, so *fetch* must check it if the stream is not trusted.
            page: Address of the first page of the stream.
        """
        self.store: GraphStore = InMemoryGraphStore()
        self.position = 0
        self._fetch = fetch
        self._first = page
        # The page with the last applied member, and the id of that member.
        self._page = page
        self._last_id: uuid.UUID | None = None

    def update(self) -> list[Changeset]:
        """Load what is new, apply it to :attr:`store` and return it, oldest first.

        The first call reads the whole stream. Later calls start at the page
        with the last applied member, because older pages never change. If
        anything fails, also in *fetch*, the reader stays as it was and
        ``update`` can be called again.

        Raises:
            ValueError: if a page is not part of a stream, a position is
                missing or exists twice, a member is incomplete or does not fit
                the graph, the links between the pages are not a simple chain,
                or the history was replaced since the last call. After a
                replaced history only a new reader helps.
            SyntaxError: if a page is not valid N-Triples.
        """
        page: str | None = self._page
        try:
            data = self._fetch(page)
        except Exception:
            if page == self._first:
                raise
            # A replaced history can be shorter, then this page is gone (404).
            # Reading from the first page tells that apart from a real error.
            page = self._first
            data = self._fetch(page)

        members: list[tuple[int, Changeset, str]] = []
        seen: set[str] = set()
        while page is not None:
            if page in seen:
                raise ValueError(f"the stream links back to page {page!r}")
            seen.add(page)
            if data is None:
                data = self._fetch(page)
            page_members, next_page = _read_page(data)
            data = None
            members += [(position, changeset, page) for position, changeset in page_members]
            page = next_page

        members.sort(key=lambda member: member[0])
        # The first page repeats members that are already applied. They are
        # checked too, so every update is as strict as reading from page 1.
        last = min(self.position, members[0][0] - 1) if members else 0
        _check_positions([position for position, _, _ in members], last)

        if self._last_id is not None and not any(
            position == self.position and changeset.id == self._last_id
            for position, changeset, _ in members
        ):
            raise ValueError(
                f"the history of the stream was replaced: position {self.position} "
                f"is no longer changeset {self._last_id}"
            )

        new = [member for member in members if member[0] > self.position]
        self._check_fit(new)
        for _, changeset, _ in new:
            self.store.apply(changeset)
        if new:
            self.position, newest, self._page = new[-1]
            self._last_id = newest.id
        return [changeset for _, changeset, _ in new]

    def _check_fit(self, members: list[tuple[int, Changeset, str]]) -> None:
        """Check that every changeset really changes what it says, without applying it.

        The stream holds only effective changes, so anything else means that
        the stream and the graph have drifted apart.
        """
        # Only the triples touched so far, instead of a copy of the store.
        touched: dict[Triple, bool] = {}
        for position, changeset, _ in members:
            for triple in changeset.removed:
                if not touched.get(triple, triple in self.store):
                    raise ValueError(
                        f"position {position} removes a triple that is not in the graph: "
                        f"{triple.n3()}"
                    )
                touched[triple] = False
            for triple in changeset.added:
                if touched.get(triple, triple in self.store):
                    raise ValueError(
                        f"position {position} adds a triple that is already in the graph: "
                        f"{triple.n3()}"
                    )
                touched[triple] = True


def _read_page(data: bytes | str | IO[bytes]) -> tuple[list[tuple[int, Changeset]], str | None]:
    """Return the members of one page with their positions, and the next page."""
    # One dataset per page: blank node labels are only unique inside a page.
    with nullcontext() if isinstance(data, bytes | str) else closing(data):
        page = ox.Dataset(ox.parse(data, format=ox.RdfFormat.N_TRIPLES))
    # An empty or foreign page would otherwise look like the end of the stream.
    if not any(_values(page, stream, TREE.view) for stream in _of_type(page, LDES.EventStream)):
        raise ValueError("not a page of an LDES stream: no ldes:EventStream with a tree:view")

    members = _read_members(page)
    _check_statements(page)

    links = {quad.object.value for quad in page.quads_for_predicate(ox.NamedNode(TREE.node))}
    if len(links) > 1:
        raise ValueError(f"a page links to more than one next page: {sorted(links)}")
    return members, next(iter(links), None)


def _check_positions(positions: Iterable[int], last: int) -> None:
    """Check that the sorted *positions* continue after *last* without a gap."""
    for position in positions:
        if position == last:
            raise ValueError(f"position {position} exists twice in the stream")
        if position != last + 1:
            raise ValueError(f"position {last + 1} is missing in the stream")
        last = position


def _read_members(graph: ox.Dataset) -> list[tuple[int, Changeset]]:
    members = graph.quads_for_predicate(ox.NamedNode(TREE.member))
    return [_read_member(graph, quad.object) for quad in members]


def _check_statements(graph: ox.Dataset) -> None:
    """Check that every statement is a change of a member, or a change would be lost."""
    statements = set(_of_type(graph, RDF.Statement))
    for quad in graph.quads_for_predicate(ox.NamedNode(TREE.member)):
        for link in (CS.addition, CS.removal):
            statements.difference_update(_values(graph, quad.object, link))
    if statements:
        raise ValueError("there is a statement that belongs to no member")


def _read_member(page: ox.Dataset, member: ox.NamedNode) -> tuple[int, Changeset]:
    position = int(_value(page, member, SDO.position).value)
    if position < 1:
        raise ValueError(f"position must be at least 1, got {position}")
    changeset = _read_changeset(page, member)
    if changeset.is_empty:
        raise ValueError(f"{member} neither adds nor removes a triple")
    return position, changeset


def _read_changeset(page: ox.Dataset, member: ox.NamedNode) -> Changeset:
    # Only a store keeps the source, the published stream does not have it.
    source = _values(page, member, DCTERMS.source)
    return Changeset(
        id=uuid.UUID(member.value),
        added=_read_statements(page, member, CS.addition),
        removed=_read_statements(page, member, CS.removal),
        author=_value(page, member, CS.creatorName).value,
        timestamp=datetime.fromisoformat(_value(page, member, CS.createdDate).value),
        source=source[0].value if source else None,
    )


def _read_statements(page: ox.Dataset, member: ox.NamedNode, link: URIRef) -> list[Triple]:
    return [
        Triple(*(_term(_value(page, node, p)) for p in (RDF.subject, RDF.predicate, RDF.object)))
        for node in _values(page, member, link)
    ]


def _of_type(page: ox.Dataset, rdf_type: URIRef) -> list:
    wanted = ox.NamedNode(RDF.type)
    quads = page.quads_for_object(ox.NamedNode(rdf_type))
    return [quad.subject for quad in quads if quad.predicate == wanted]


def _values(page: ox.Dataset, node: ox.NamedNode | ox.BlankNode, predicate: URIRef) -> list:
    wanted = ox.NamedNode(predicate)
    return [quad.object for quad in page.quads_for_subject(node) if quad.predicate == wanted]


def _value(page: ox.Dataset, node: ox.NamedNode | ox.BlankNode, predicate: URIRef):
    values = _values(page, node, predicate)
    if len(values) != 1:
        raise ValueError(f"{node} must have exactly one <{predicate}>, got {len(values)}")
    return values[0]


def _term(term: ox.NamedNode | ox.BlankNode | ox.Literal) -> URIRef | Literal:
    """Turn a pyoxigraph term into the rdflib term; ``Triple`` checks it."""
    if not isinstance(term, ox.Literal):
        return URIRef(term.value)
    if term.language is not None:
        return Literal(term.value, lang=term.language)
    # normalize=False, or rdflib turns "2026-12-18Z"^^xsd:date into "2026-12-18".
    return Literal(term.value, datatype=URIRef(term.datatype.value), normalize=False)
