import uuid
from datetime import UTC, datetime, timedelta

import pytest
from rdflib import RDF, XSD, BNode, Literal, Namespace, URIRef
from rdflib.compare import isomorphic
from rdflib.namespace import SDO

from kgg_core import (
    Changeset,
    InMemoryGraphStore,
    KnowledgeGraph,
    PageNotFoundError,
    Triple,
    ldes_page,
)
from kgg_core.testing import ALICE_AGE, ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME

# The vocabularies are written out here instead of imported from kgg_core.ldes,
# so a typo in an IRI in the code makes the tests fail.
LDES = Namespace("https://w3id.org/ldes#")
TREE = Namespace("https://w3id.org/tree#")
CS = Namespace("http://purl.org/vocab/changeset/schema#")

STREAM = URIRef("http://example.org/ldes")
# A "#" is allowed in the graph IRI, only the stream IRI must not have one.
GRAPH = URIRef("http://example.org/data#graph")
PREDICATE = URIRef("http://example.org/p")
T0 = datetime(2026, 12, 12, 10, 0, tzinfo=UTC)


def make_graph():
    return KnowledgeGraph(InMemoryGraphStore())


def item(i):
    """A distinct triple per number, so every write changes the graph."""
    return Triple(URIRef(f"http://example.org/item/{i}"), PREDICATE, Literal(i))


def graph_with(count):
    """A graph whose history has *count* changesets, one per added triple."""
    graph = make_graph()
    for i in range(count):
        graph.add([item(i)], author="alice")
    return graph


def page(graph, number, page_size=3):
    return graph.ldes_page(number, stream_iri=STREAM, graph_iri=GRAPH, page_size=page_size)


def page_iri(number):
    return URIRef(f"{STREAM}?page={number}")


def member_iri(changeset):
    return URIRef(f"urn:uuid:{changeset.id}")


def members(g):
    return set(g.objects(STREAM, TREE.member))


def positions(g):
    """Map every member on the page to its sequence number."""
    return {member: int(g.value(member, SDO.position)) for member in members(g)}


def statements(g, member, link):
    """Return the statement nodes under *link* and the triples they describe."""
    nodes = list(g.objects(member, link))
    triples = {
        (g.value(node, RDF.subject), g.value(node, RDF.predicate), g.value(node, RDF.object))
        for node in nodes
    }
    return nodes, triples


def relations(g, number):
    return list(g.objects(page_iri(number), TREE.relation))


def immutable(g, number):
    """Return the ``ldes:immutable`` value of the page, ``None`` if it has none."""
    return g.value(page_iri(number), LDES.immutable)


def assert_head(g, number):
    assert (STREAM, RDF.type, LDES.EventStream) in g
    assert (STREAM, LDES.sequencePath, SDO.position) in g
    assert list(g.objects(STREAM, TREE.view)) == [page_iri(number)]


# --- stream head ------------------------------------------------------


@pytest.mark.parametrize("number", [1, 2])
def test_head_is_complete_on_every_page(number):
    g = page(graph_with(4), number)
    assert_head(g, number)


def test_head_has_no_timestamp_or_version_path():
    g = page(graph_with(1), 1)
    assert (STREAM, LDES.timestampPath, None) not in g
    assert (STREAM, LDES.versionOfPath, None) not in g


def test_empty_history_gives_an_empty_first_page():
    g = page(make_graph(), 1)
    assert_head(g, 1)
    assert members(g) == set()
    assert relations(g, 1) == []


# --- members ----------------------------------------------------------


def test_member_of_an_update():
    graph = make_graph()
    added = graph.add([ALICE_KNOWS_BOB], author="alice")
    updated = graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="bob")
    g = page(graph, 1)
    member = member_iri(updated)

    assert member in members(g)
    assert (member, RDF.type, CS.ChangeSet) in g
    assert g.value(member, CS.subjectOfChange) == GRAPH
    position = g.value(member, SDO.position)
    assert position == Literal(2)
    assert position.datatype == XSD.integer
    created = g.value(member, CS.createdDate)
    assert created == Literal(updated.timestamp)
    assert created.datatype == XSD.dateTime
    assert g.value(member, CS.creatorName) == Literal("bob")

    added_nodes, added_triples = statements(g, member, CS.addition)
    removed_nodes, removed_triples = statements(g, member, CS.removal)
    assert added_triples == {ALICE_KNOWS_CAROL.as_tuple()}
    assert removed_triples == {ALICE_KNOWS_BOB.as_tuple()}
    for node in added_nodes + removed_nodes:
        assert isinstance(node, BNode)
        assert (node, RDF.type, RDF.Statement) in g

    # The first member added ALICE_KNOWS_BOB, the second removed it. Each needs
    # its own statement node: a client reads every blank node only once.
    first_nodes, _ = statements(g, member_iri(added), CS.addition)
    assert set(first_nodes).isdisjoint(removed_nodes)


def test_three_triples_keep_their_objects():
    graph = make_graph()
    changeset = graph.add([ALICE_KNOWS_BOB, ALICE_NAME, ALICE_AGE], author="alice")
    g = page(graph, 1)
    member = member_iri(changeset)

    nodes, triples = statements(g, member, CS.addition)
    assert len(set(nodes)) == 3
    # Literal equality includes the language tag and the datatype.
    assert triples == {ALICE_KNOWS_BOB.as_tuple(), ALICE_NAME.as_tuple(), ALICE_AGE.as_tuple()}
    assert (member, CS.removal, None) not in g


def test_positions_follow_the_history_not_the_timestamps():
    def at(minutes, triple):
        return Changeset(
            id=uuid.uuid4(),
            added=[triple],
            removed=[],
            author="alice",
            timestamp=T0 + timedelta(minutes=minutes),
        )

    graph = make_graph()
    first = graph.apply(at(10, item(1)))
    # An empty write is not in the history and must not use up a number.
    graph.add([item(1)], author="alice")
    backwards = graph.apply(at(0, item(2)))
    same_time = graph.apply(at(0, item(3)))
    g = page(graph, 1)
    assert positions(g) == {
        member_iri(first): 1,
        member_iri(backwards): 2,
        member_iri(same_time): 3,
    }


# --- pages and links --------------------------------------------------


def test_members_are_split_into_pages():
    graph = graph_with(7)
    history = graph.history
    for number, start, end in [(1, 0, 3), (2, 3, 6), (3, 6, 7)]:
        g = page(graph, number)
        expected = {member_iri(cs): i + 1 for i, cs in enumerate(history) if start <= i < end}
        assert (page_iri(number), RDF.type, TREE.Node) in g
        # A graph has no order, so the order is checked through the positions.
        assert positions(g) == expected
        # No data of members from other pages.
        assert set(g.subjects(RDF.type, CS.ChangeSet)) == set(expected)
    last = page(graph, 3)
    assert relations(last, 3) == []
    # The last page still gets members, so clients must fetch it again.
    assert immutable(last, 3) is None


def test_full_page_does_not_change_when_members_are_added():
    graph = graph_with(6)
    before = page(graph, 2)
    graph.add([item(6)], author="alice")
    assert isomorphic(page(graph, 2), before)


@pytest.mark.parametrize("number", [1, 2])
def test_full_page_links_to_the_next_page(number):
    g = page(graph_with(7), number)
    [relation] = relations(g, number)
    assert (relation, RDF.type, TREE.GreaterThanOrEqualToRelation) in g
    assert g.value(relation, TREE.node) == page_iri(number + 1)
    assert g.value(relation, TREE.path) == SDO.position
    value = g.value(relation, TREE.value)
    assert value == Literal(number * 3 + 1)
    assert value.datatype == XSD.integer
    # Clients check ldes:immutable before the Cache-Control header.
    flag = immutable(g, number)
    assert flag == Literal(True)
    assert flag.datatype == XSD.boolean


def test_exactly_full_last_page_links_to_an_empty_page():
    graph = graph_with(6)
    full = page(graph, 2)
    [relation] = relations(full, 2)
    assert full.value(relation, TREE.node) == page_iri(3)
    assert immutable(full, 2) == Literal(True)
    g = page(graph, 3)
    assert_head(g, 3)
    assert members(g) == set()
    assert relations(g, 3) == []
    assert immutable(g, 3) is None


class HistoryWithWriteDuringRead(list):
    """A history that gets *extra* appended right after a page has been sliced from it.

    This is a write from another request that comes in while the page is built.
    """

    def __init__(self, changesets, extra):
        super().__init__(changesets)
        self.extra = extra

    def __getitem__(self, key):
        result = super().__getitem__(key)
        if isinstance(key, slice) and self.extra is not None:
            self.append(self.extra)
            self.extra = None
        return result


def test_write_during_page_build_does_not_link_a_short_page():
    first, second, third = graph_with(3).history
    history = HistoryWithWriteDuringRead([first, second], extra=third)
    g = ldes_page(history, 1, stream_iri=STREAM, graph_iri=GRAPH, page_size=3)
    assert positions(g) == {member_iri(first): 1, member_iri(second): 2}
    # A link would mark the page as full, so django would cache it and
    # clients would never see the third member.
    assert relations(g, 1) == []
    assert immutable(g, 1) is None


def test_default_page_size_is_100():
    graph = graph_with(101)
    first = graph.ldes_page(1, stream_iri=STREAM, graph_iri=GRAPH)
    second = graph.ldes_page(2, stream_iri=STREAM, graph_iri=GRAPH)
    assert len(members(first)) == 100
    [relation] = relations(first, 1)
    assert first.value(relation, TREE.value) == Literal(101)
    assert len(members(second)) == 1


# --- errors -----------------------------------------------------------


@pytest.mark.parametrize(("count", "last"), [(7, 3), (6, 3), (0, 1)])
def test_page_after_the_last_raises(count, last):
    graph = graph_with(count)
    page(graph, last)
    with pytest.raises(PageNotFoundError):
        page(graph, last + 1)
    assert issubclass(PageNotFoundError, KeyError)


@pytest.mark.parametrize(("number", "page_size"), [(0, 3), (1, 0)])
def test_page_and_page_size_must_be_positive(number, page_size):
    with pytest.raises(ValueError):
        page(graph_with(1), number, page_size=page_size)


@pytest.mark.parametrize(
    ("name", "value", "error"),
    [
        ("stream_iri", str(STREAM), TypeError),
        ("graph_iri", str(GRAPH), TypeError),
        ("stream_iri", URIRef("not an iri"), ValueError),
        ("graph_iri", URIRef("not an iri"), ValueError),
        ("stream_iri", URIRef("http://example.org/ldes?x=1"), ValueError),
        ("stream_iri", URIRef("http://example.org/ldes#top"), ValueError),
    ],
)
def test_invalid_iris_raise_even_on_an_empty_history(name, value, error):
    iris = {"stream_iri": STREAM, "graph_iri": GRAPH, name: value}
    with pytest.raises(error):
        make_graph().ldes_page(1, **iris)


# --- function and method ----------------------------------------------


def test_function_and_method_give_the_same_page():
    graph = graph_with(7)
    from_function = ldes_page(graph.history, 2, stream_iri=STREAM, graph_iri=GRAPH, page_size=3)
    assert isomorphic(from_function, page(graph, 2))
