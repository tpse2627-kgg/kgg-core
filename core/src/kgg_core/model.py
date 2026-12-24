"""Core data model of the Knowledge Graph Generator: triples and changesets.

A :class:`Triple` is one RDF statement. A :class:`Changeset` groups the triples
that one write adds and removes, together with who made it, when and from
where. Every change to a graph is described by a changeset, which is what the
history and the LDES stream are built from.

See ``docs/decisions/0001-triple-and-changeset-model.md`` for the reasoning.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from functools import lru_cache

import pyoxigraph as ox
from rdflib import XSD, Literal, URIRef

__all__ = ["Changeset", "Object", "Triple"]

Object = URIRef | Literal
"""The terms allowed in the object position of a triple."""

# rdflib accepts invalid IRIs and language tags with at most a warning, but
# pyoxigraph rejects them. Checking with pyoxigraph itself means every store
# accepts exactly what the pyoxigraph store can hold.


def _check_iri(term: object, position: str) -> None:
    if not isinstance(term, URIRef):
        raise TypeError(f"{position} must be a URIRef, got {type(term).__name__}: {term!r}")
    try:
        ox.NamedNode(str(term))
    except ValueError as error:
        message = f"{position} is not a valid absolute IRI: {str(term)!r} ({error})"
        raise ValueError(message) from None


@lru_cache(maxsize=4096)
def _canonical(lexical: str, datatype: str) -> str:
    """Return the lexical form pyoxigraph stores for a typed literal.

    pyoxigraph only canonicalises when it stores a literal ("1.50"^^xsd:decimal
    becomes "1.5"), so the literal goes through a small in-memory store. The
    cache saves that for values that come up again, e.g. from query results.
    """
    store = ox.Store()
    node = ox.NamedNode("urn:kgg:canonical")
    store.add(ox.Quad(node, node, ox.Literal(lexical, datatype=ox.NamedNode(datatype))))
    return next(iter(store)).object.value


def _check_object(term: object) -> Object:
    """Check an object term and return it, with ``xsd:string`` made a plain literal."""
    if isinstance(term, URIRef):
        _check_iri(term, "object")
        return term
    if not isinstance(term, Literal):
        kind = type(term).__name__
        raise TypeError(f"object must be a URIRef or Literal, got {kind}: {term!r}")
    if term.datatype == XSD.string:
        term = Literal(str(term))
    if term.datatype is not None:
        _check_iri(term.datatype, "object datatype")
    try:
        # Catches invalid language tags and text pyoxigraph cannot encode,
        # e.g. a lone surrogate from json.loads('"\ud800"').
        ox.Literal(str(term), language=term.language)
    except ValueError as error:
        raise ValueError(f"object is not a valid literal: {term!r} ({error})") from None
    # Take the form pyoxigraph stores, so the history shows what the store holds.
    if term.datatype is not None:
        lexical = _canonical(str(term), str(term.datatype))
        if lexical != str(term):
            # normalize=False, or rdflib turns "10"^^xsd:double back into "10.0".
            return Literal(lexical, datatype=term.datatype, normalize=False)
    elif term.language is not None and term.language != term.language.lower():
        return Literal(str(term), lang=term.language.lower())
    return term


@dataclass(frozen=True, slots=True)
class Triple:
    """One RDF statement: *subject* *predicate* *object*.

    The terms are rdflib terms. The subject and predicate are IRIs
    (:class:`~rdflib.URIRef`), the object is an IRI or a
    :class:`~rdflib.Literal`. Blank nodes are not accepted, because they have
    no stable identity and could not be edited or deleted later. Plain strings
    are not accepted either, since ``"Alice"`` could mean an IRI or a literal.

    Triples are immutable and hashable, so they can be used in sets and as
    dictionary keys. Two triples are equal when their terms are equal under
    RDF term equality (a literal's datatype and language tag count).

    A literal typed ``xsd:string`` is stored as a plain literal, since RDF 1.1
    treats ``"x"^^xsd:string`` and ``"x"`` as the same value but rdflib does
    not. This keeps the in-memory store and pyoxigraph consistent.
    Other typed literals and language tags get the form pyoxigraph stores, so
    ``"1.50"^^xsd:decimal`` becomes ``"1.5"`` and ``@en-US`` becomes ``@en-us``.

    Raises:
        TypeError: if a term has the wrong type.
        ValueError: if an IRI, including a literal's datatype, is not a valid
            absolute IRI, or a language tag is not valid BCP 47.
    """

    subject: URIRef
    predicate: URIRef
    object: Object

    def __post_init__(self) -> None:
        _check_iri(self.subject, "subject")
        _check_iri(self.predicate, "predicate")
        object.__setattr__(self, "object", _check_object(self.object))

    def __reduce__(self):
        # Rebuild copies and pickles through __post_init__: rdflib's own pickling
        # drops normalize=False, so "10"^^xsd:double would come back as "10.0".
        return (type(self), self.as_tuple())

    @classmethod
    def from_tuple(cls, terms: tuple[object, object, object]) -> Triple:
        """Build a triple from an rdflib ``(s, p, o)`` tuple, e.g. from ``Graph.triples()``."""
        subject, predicate, obj = terms
        return cls(subject, predicate, obj)  # type: ignore[arg-type]

    def as_tuple(self) -> tuple[URIRef, URIRef, Object]:
        """Return the triple as an rdflib ``(s, p, o)`` tuple, e.g. for ``Graph.add()``."""
        return (self.subject, self.predicate, self.object)

    def n3(self) -> str:
        """Return the triple as one line of N-Triples, e.g. for logs and error messages."""
        return f"{self.subject.n3()} {self.predicate.n3()} {self.object.n3()} ."


@dataclass(frozen=True)
class Changeset:
    """One write to a graph: the triples it adds and removes, and its metadata.

    An update of a triple is a single changeset that removes the old triple and
    adds the new one. A triple cannot be in both ``added`` and ``removed``, so
    applying a changeset gives the same result whatever the order of the two
    steps. An empty changeset is valid; see :attr:`is_empty`.

    Use :meth:`create` to make a new changeset; it generates the ``id`` and
    the ``timestamp``. The constructor is for rebuilding a stored changeset.

    Attributes:
        id: Unique id of the changeset, later used as the LDES member id.
        added: Triples the changeset adds to the graph.
        removed: Triples the changeset removes from the graph.
        author: Who made the change, e.g. a user name or a client system.
        timestamp: When the change was made, always timezone-aware UTC.
        source: Where the triples come from, e.g. a file name or an API
            client, or ``None`` if unknown.

    Raises:
        TypeError: if ``added`` or ``removed`` contains something other than
            a :class:`Triple`, or ``id``, ``author``, ``timestamp`` or
            ``source`` has the wrong type.
        ValueError: if a triple is both added and removed, ``author`` is
            empty, or ``timestamp`` has no timezone.
    """

    id: uuid.UUID
    added: frozenset[Triple]
    removed: frozenset[Triple]
    author: str
    timestamp: datetime
    source: str | None = None

    def __post_init__(self) -> None:
        # Accept any iterable and store it as a frozenset, so a changeset is
        # immutable and hashable however it was built.
        added = frozenset(self.added)
        removed = frozenset(self.removed)
        for triple in added | removed:
            if not isinstance(triple, Triple):
                raise TypeError(
                    f"changesets contain Triple objects, got {type(triple).__name__}: {triple!r}"
                )
        overlap = added & removed
        if overlap:
            listed = ", ".join(sorted(t.n3() for t in overlap))
            raise ValueError(f"triples cannot be both added and removed: {listed}")
        if not isinstance(self.id, uuid.UUID):
            raise TypeError(f"id must be a UUID, got {type(self.id).__name__}")
        if not isinstance(self.author, str):
            raise TypeError(f"author must be a str, got {type(self.author).__name__}")
        if self.source is not None and not isinstance(self.source, str):
            raise TypeError(f"source must be a str or None, got {type(self.source).__name__}")
        if not self.author.strip():
            raise ValueError("author must not be empty")
        if not isinstance(self.timestamp, datetime):
            raise TypeError(f"timestamp must be a datetime, got {type(self.timestamp).__name__}")
        if self.timestamp.tzinfo is None or self.timestamp.utcoffset() is None:
            raise ValueError("timestamp must be timezone-aware")

        object.__setattr__(self, "added", added)
        object.__setattr__(self, "removed", removed)
        object.__setattr__(self, "timestamp", self.timestamp.astimezone(UTC))

    @classmethod
    def create(
        cls,
        *,
        added: Iterable[Triple] = (),
        removed: Iterable[Triple] = (),
        author: str,
        source: str | None = None,
        id: uuid.UUID | None = None,
    ) -> Changeset:
        """Make a new changeset with the current time as timestamp.

        It gets *id* if given, for a write a client may repeat, else a fresh one.
        """
        return cls(
            id=uuid.uuid4() if id is None else id,
            added=added,
            removed=removed,
            author=author,
            timestamp=datetime.now(UTC),
            source=source,
        )

    @property
    def is_empty(self) -> bool:
        """``True`` if the changeset neither adds nor removes any triple."""
        return not self.added and not self.removed
