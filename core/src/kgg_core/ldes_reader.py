"""Rebuild the current graph from its LDES stream, the way back from :mod:`kgg_core.ldes`.

:func:`graph_from_ldes` reads a whole stream and returns the graph.
:class:`LdesReader` does the same and can then continue with what is new. Both
use only the pages of the stream, never our own history.

The caller passes a function that loads one page, so the core needs no HTTP
library. The pages are read with pyoxigraph, because rdflib fails on IRIs with
a non-breaking space.

See ``docs/decisions/0004-ldes-event-stream.md`` for the reasoning.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from datetime import datetime
from typing import IO

import pyoxigraph as ox
from rdflib import RDF, Literal, URIRef
from rdflib.namespace import SDO

from kgg_core.ldes import CS, TREE
from kgg_core.model import Changeset, Triple
from kgg_core.store import GraphStore, InMemoryGraphStore

__all__ = ["LdesReader", "graph_from_ldes"]

FetchPage = Callable[[str], bytes | str | IO[bytes]]
"""Loads the page with the given address and returns it as N-Triples."""


def graph_from_ldes(fetch: FetchPage, page: str) -> GraphStore:
    """Return the current graph of the stream that starts at *page*.

    Takes the same arguments and raises the same errors as :class:`LdesReader`.
    """
    reader = LdesReader(fetch, page)
    reader.update()
    return reader.store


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
                ``bytes``, ``str`` or an open binary file.
            page: Address of the first page of the stream.
        """
        self.store: GraphStore = InMemoryGraphStore()
        self.position = 0
        self._fetch = fetch
        self._page = page

    def update(self) -> list[Changeset]:
        """Load what is new, apply it to :attr:`store` and return it, oldest first.

        The first call reads the whole stream. Later calls start at the last
        page read so far, because only that page can have new members. If
        anything fails, also in *fetch*, the reader stays as it was and
        ``update`` can be called again.

        Raises:
            ValueError: if a position is missing or exists twice, a member is
                incomplete, or the links between the pages are not a simple chain.
            SyntaxError: if a page is not valid N-Triples.
        """
        members: list[tuple[int, Changeset]] = []
        seen: set[str] = set()
        page, next_page = self._page, self._page
        while next_page is not None:
            page = next_page
            if page in seen:
                raise ValueError(f"the stream links back to page {page!r}")
            seen.add(page)
            page_members, next_page = _read_page(self._fetch(page))
            members += page_members

        members.sort(key=lambda member: member[0])
        # The first page can repeat members that are already applied. They are
        # checked too, so every update is as strict as reading from page 1.
        last = min(self.position, members[0][0] - 1) if members else 0
        for position, _ in members:
            if position == last:
                raise ValueError(f"position {position} exists twice in the stream")
            if position != last + 1:
                raise ValueError(f"position {last + 1} is missing in the stream")
            last = position

        new = [changeset for position, changeset in members if position > self.position]
        for changeset in new:
            self.store.apply(changeset)
        self.position += len(new)
        self._page = page
        return new


def _read_page(data: bytes | str | IO[bytes]) -> tuple[list[tuple[int, Changeset]], str | None]:
    """Return the members of one page with their positions, and the next page."""
    # One dataset per page: blank node labels are only unique inside a page.
    page = ox.Dataset(ox.parse(data, format=ox.RdfFormat.N_TRIPLES))
    members = [
        _read_member(page, quad.object)
        for quad in page.quads_for_predicate(ox.NamedNode(TREE.member))
    ]
    links = {quad.object.value for quad in page.quads_for_predicate(ox.NamedNode(TREE.node))}
    if len(links) > 1:
        raise ValueError(f"a page links to more than one next page: {sorted(links)}")
    return members, next(iter(links), None)


def _read_member(page: ox.Dataset, member: ox.NamedNode) -> tuple[int, Changeset]:
    position = int(_value(page, member, SDO.position).value)
    if position < 1:
        raise ValueError(f"position must be at least 1, got {position}")
    changeset = Changeset(
        id=uuid.UUID(member.value),
        added=_read_statements(page, member, CS.addition),
        removed=_read_statements(page, member, CS.removal),
        author=_value(page, member, CS.creatorName).value,
        timestamp=datetime.fromisoformat(_value(page, member, CS.createdDate).value),
    )
    return position, changeset


def _read_statements(page: ox.Dataset, member: ox.NamedNode, link: URIRef) -> list[Triple]:
    return [
        Triple(*(_term(_value(page, node, p)) for p in (RDF.subject, RDF.predicate, RDF.object)))
        for node in _values(page, member, link)
    ]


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
