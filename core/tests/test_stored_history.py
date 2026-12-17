"""The stored form of the history: written with member_triples(), read with read_history()."""

import uuid
from datetime import UTC, datetime, timedelta

import pyoxigraph as ox
import pytest
from rdflib import RDF, XSD, Graph, Literal, Namespace, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import DCTERMS, SDO

from kgg_core import Changeset, Triple, ldes_page, member_triples, read_history
from kgg_core.testing import ALICE, ALICE_AGE, ALICE_KNOWS_BOB, ALICE_NAME, NAME

TREE = Namespace("https://w3id.org/tree#")
CS = Namespace("http://purl.org/vocab/changeset/schema#")

STREAM = URIRef("http://example.org/ldes")
GRAPH = URIRef("http://example.org/graph")
T0 = datetime(2026, 12, 16, 10, 0, 0, 123456, tzinfo=UTC)


def changeset(added=(), removed=(), author="alice", source=None, timestamp=T0):
    return Changeset(uuid.uuid4(), added, removed, author, timestamp, source)


def member_iri(cs):
    return URIRef(f"urn:uuid:{cs.id}")


def stored(*numbered):
    """Store ``(changeset, position)`` pairs, as a store does, and return the rdflib graph."""
    g = Graph()
    for cs, position in numbered:
        for triple in member_triples(cs, position, GRAPH, with_source=True):
            g.add(triple)
        if position is not None:
            g.add((STREAM, TREE.member, member_iri(cs)))
    return g


def read(g):
    quads = ox.parse(g.serialize(format="nt"), format=ox.RdfFormat.N_TRIPLES)
    return read_history(ox.Dataset(quads))


# --- writing ----------------------------------------------------------


def test_stored_member_is_the_published_member_plus_the_source():
    cs = changeset([ALICE_NAME], [ALICE_AGE], source="C:/secret/import.ttl")
    page = ldes_page([cs], 1, stream_iri=STREAM, graph_iri=GRAPH)
    published = Graph()
    for triple in member_triples(cs, 1, GRAPH):
        published.add(triple)

    assert (member_iri(cs), DCTERMS.source, None) not in page
    assert "secret" not in page.serialize(format="nt")
    # Without the stream head and tree:member, the page is exactly this member.
    for subject in (STREAM, URIRef(f"{STREAM}?page=1")):
        page.remove((subject, None, None))
    assert isomorphic(page, published)

    with_source = stored((cs, 1))
    with_source.remove((STREAM, None, None))
    assert with_source.value(member_iri(cs), DCTERMS.source) == Literal("C:/secret/import.ttl")
    with_source.remove((member_iri(cs), DCTERMS.source, None))
    assert isomorphic(with_source, published)


def test_empty_changeset_is_stored_without_a_position():
    cs = changeset(author="bob")
    g = stored((cs, None))

    assert (member_iri(cs), RDF.type, CS.ChangeSet) in g
    assert g.value(member_iri(cs), CS.creatorName) == Literal("bob")
    assert g.value(member_iri(cs), CS.createdDate).datatype == XSD.dateTime
    assert (None, SDO.position, None) not in g


# --- reading back -----------------------------------------------------


def test_nothing_stored_gives_an_empty_history():
    assert read(Graph()) == []


def test_history_loads_back_equal():
    first = changeset([ALICE_KNOWS_BOB, ALICE_NAME], source="api")
    second = changeset([ALICE_AGE], [ALICE_NAME], author='a "b"\nc\r\\')
    assert read(stored((first, 1), (second, 2))) == [first, second]


def test_history_is_ordered_by_position_not_by_text_or_timestamp():
    changesets = [
        changeset([Triple(ALICE, NAME, Literal(str(i)))], timestamp=T0 - timedelta(days=i))
        for i in range(12)
    ]
    numbered = list(enumerate(changesets, start=1))
    g = stored(*((cs, position) for position, cs in reversed(numbered)))
    assert read(g) == changesets


def test_empty_changesets_are_returned_after_the_members():
    member = changeset([ALICE_NAME])
    late = changeset(timestamp=T0 + timedelta(seconds=2), source="api")
    early = changeset(timestamp=T0 + timedelta(seconds=1))
    assert read(stored((late, None), (early, None), (member, 1))) == [member, early, late]


@pytest.mark.parametrize("microsecond", [0, 1, 500000, 999999])
def test_timestamps_load_back_equal(microsecond):
    cs = changeset([ALICE_NAME], timestamp=T0.replace(microsecond=microsecond))
    assert read(stored((cs, 1))) == [cs]


# --- errors instead of a wrong history --------------------------------


@pytest.mark.parametrize(
    ("positions", "message"),
    [([1, 3], "position 2 is missing"), ([2], "position 1 is missing"), ([1, 1], "position 1")],
)
def test_gaps_and_repeated_positions_raise(positions, message):
    changesets = [changeset([Triple(ALICE, NAME, Literal(i))]) for i in range(len(positions))]
    with pytest.raises(ValueError, match=message):
        read(stored(*zip(changesets, positions, strict=True)))


def test_changes_outside_of_the_stream_raise():
    # A changeset with changes but without a position would silently drop out.
    with pytest.raises(ValueError, match="not a member"):
        read(stored((changeset([ALICE_NAME]), None)))


def test_statement_without_a_changeset_raises():
    # The member still has another change, so it does not look incomplete on its own.
    cs = changeset([ALICE_NAME, ALICE_AGE])
    g = stored((cs, 1), (changeset(), None))
    g.remove((member_iri(cs), CS.addition, next(g.objects(member_iri(cs), CS.addition))))

    with pytest.raises(ValueError, match="statement that belongs to no member"):
        read(g)


def test_statement_of_something_that_is_not_a_changeset_raises():
    # Without its type and tree:member the second changeset is not read at all.
    lost = changeset([ALICE_AGE])
    g = stored((changeset([ALICE_NAME]), 1), (lost, 2))
    g.remove((member_iri(lost), RDF.type, None))
    g.remove((STREAM, TREE.member, member_iri(lost)))

    with pytest.raises(ValueError, match="statement that belongs to no member"):
        read(g)
