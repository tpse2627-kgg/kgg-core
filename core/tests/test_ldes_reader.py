import io
import re

import pytest
from rdflib import RDF, XSD, BNode, Literal, Namespace, URIRef
from rdflib.namespace import SDO

from kgg_core import (
    Changeset,
    GraphStore,
    InMemoryGraphStore,
    KnowledgeGraph,
    LdesReader,
    Triple,
    graph_from_ldes,
)
from kgg_core.testing import ALICE_AGE, ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME

LDES = Namespace("https://w3id.org/ldes#")
TREE = Namespace("https://w3id.org/tree#")
CS = Namespace("http://purl.org/vocab/changeset/schema#")

STREAM = "http://example.org/ldes"
GRAPH = URIRef("http://example.org/graph")
S = URIRef("http://example.org/s")
P = URIRef("http://example.org/p")


class Server:
    """Serves the history of *graph* as ``GET /ldes`` does: N-Triples bytes per page.

    ``change_page(number, g)`` can damage a page before it is sent.
    """

    def __init__(self, graph, page_size=2, change_page=None):
        self.graph = graph
        self.page_size = page_size
        self.change_page = change_page
        self.requests = []

    def fetch(self, url):
        self.requests.append(url)
        number = int(url.partition("?page=")[2] or 1)
        g = self.graph.ldes_page(
            number, stream_iri=URIRef(STREAM), graph_iri=GRAPH, page_size=self.page_size
        )
        if self.change_page:
            self.change_page(number, g)
        return g.serialize(format="nt", encoding="utf-8")


def item(i):
    return Triple(URIRef(f"http://example.org/item/{i}"), P, Literal(i))


def graph_with(count):
    """A graph whose history has *count* changesets, one per added triple."""
    graph = KnowledgeGraph(InMemoryGraphStore())
    for i in range(count):
        graph.add([item(i)], author="alice")
    return graph


def edited_graph():
    """Seven changesets: adds, an update, deletes and a triple that is added again."""
    graph = KnowledgeGraph(InMemoryGraphStore())
    graph.add([ALICE_KNOWS_BOB, ALICE_NAME], author="alice")
    graph.add([ALICE_AGE], author="alice")
    graph.delete([ALICE_KNOWS_BOB], author="bob")
    graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="bob")
    graph.delete([ALICE_NAME], author="bob")
    graph.add([ALICE_KNOWS_BOB], author="alice")
    return graph


def triples(store):
    return set(store.triples())


def member_at(g, position):
    return g.value(predicate=SDO.position, object=Literal(position, datatype=XSD.integer))


# --- rebuild the whole graph ------------------------------------------


def test_rebuilt_graph_equals_the_original():
    graph = edited_graph()
    server = Server(graph)
    rebuilt = graph_from_ldes(server.fetch, STREAM)
    assert isinstance(rebuilt, GraphStore)
    assert triples(rebuilt) == {ALICE_AGE, ALICE_KNOWS_CAROL, ALICE_KNOWS_BOB}
    assert triples(rebuilt) == triples(graph.store)
    assert server.requests == [STREAM] + [f"{STREAM}?page={n}" for n in (2, 3, 4)]


@pytest.mark.parametrize("count", [0, 1, 2, 4])
def test_short_streams_and_full_last_pages(count):
    graph = graph_with(count)
    assert triples(graph_from_ldes(Server(graph).fetch, STREAM)) == triples(graph.store)


def test_terms_survive_n_triples():
    graph = KnowledgeGraph(InMemoryGraphStore())
    objects = [
        URIRef("http://example.org/a b"),
        Literal("plain"),
        Literal('quote " backslash \\ newline \n umlaut ü'),
        Literal("Darmstadt", lang="de"),
        Literal("colour", lang="en-GB"),
        Literal("42", datatype=XSD.integer),
        Literal("1.50", datatype=XSD.decimal),
        Literal("10", datatype=XSD.double, normalize=False),
        Literal("49.87282534", datatype=XSD.double),
        Literal("true", datatype=XSD.boolean),
        Literal("2026-12-18", datatype=XSD.date),
        Literal("2026-12-18Z", datatype=XSD.date, normalize=False),
        Literal("not a number", datatype=XSD.integer),
        Literal("x", datatype=URIRef("http://example.org/type")),
    ]
    for obj in objects:
        graph.add([Triple(S, P, obj)], author="alice")
    nbsp = URIRef("http://example.org/s s")
    graph.add([Triple(nbsp, URIRef("http://example.org/p p"), nbsp)], author="alice")

    rebuilt = graph_from_ldes(Server(graph, page_size=5).fetch, STREAM)
    assert len(rebuilt) == len(objects) + 1
    assert triples(rebuilt) == triples(graph.store)


def test_blank_node_labels_may_repeat_on_every_page():
    # Labels are only valid inside one document, "_:b0" on page 2 is a new node.
    graph = edited_graph()
    server = Server(graph)

    def fetch(url):
        labels = {}
        return re.sub(
            r"_:\w+",
            lambda match: labels.setdefault(match[0], f"_:b{len(labels)}"),
            server.fetch(url).decode(),
        )

    assert triples(graph_from_ldes(fetch, STREAM)) == triples(graph.store)


def test_members_are_sorted_over_all_pages():
    # The last two positions trade places, so the delete is on the page before
    # the add it belongs to.
    graph = graph_with(1)
    graph.add([ALICE_NAME], author="alice")
    graph.delete([ALICE_NAME], author="alice")
    pages = {}

    def swap(number, g):
        pages[number] = g

    server = Server(graph, change_page=swap)
    server.fetch(STREAM)
    server.fetch(f"{STREAM}?page=2")
    add, delete = member_at(pages[1], 2), member_at(pages[2], 3)
    for source, target, member in ((pages[1], pages[2], add), (pages[2], pages[1], delete)):
        moved = [t for t in source if t[0] == member or t[2] == member]
        moved += [t for node in source.objects(member) for t in source.triples((node, None, None))]
        for triple in moved:
            source.remove(triple)
            target.add(triple)

    def fetch(url):
        return pages[2 if "page=2" in url else 1].serialize(format="nt")

    assert triples(graph_from_ldes(fetch, STREAM)) == {item(0)}


# --- continue after the last position ---------------------------------


def test_update_returns_the_changesets_of_the_stream():
    graph = edited_graph()
    assert LdesReader(Server(graph).fetch, STREAM).update() == list(graph.history)


@pytest.mark.parametrize("before", [0, 1, 2, 3, 4])
def test_continuing_gives_the_same_graph_as_starting_again(before):
    graph = graph_with(before)
    server = Server(graph)
    reader = LdesReader(server.fetch, STREAM)
    reader.update()
    assert reader.position == before

    graph.add([ALICE_KNOWS_BOB], author="alice")
    graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="bob")
    graph.delete([ALICE_KNOWS_CAROL], author="bob")
    graph.add([ALICE_KNOWS_BOB], author="alice")

    assert reader.update() == list(graph.history[before:])
    assert reader.position == before + 4
    assert triples(reader.store) == triples(graph.store)
    assert triples(reader.store) == triples(graph_from_ldes(server.fetch, STREAM))


def test_continuing_loads_only_the_last_page_and_new_ones():
    graph = graph_with(5)
    server = Server(graph)
    reader = LdesReader(server.fetch, STREAM)
    reader.update()

    server.requests.clear()
    assert reader.update() == []
    assert server.requests == [f"{STREAM}?page=3"]

    server.requests.clear()
    graph.add([item(5)], author="alice")
    assert reader.update() == [graph.history[-1]]
    assert server.requests == [f"{STREAM}?page=3", f"{STREAM}?page=4"]


# --- errors instead of a wrong graph ----------------------------------


def drop_member(position):
    def change(number, g):
        member = member_at(g, position)
        if member is not None:
            for node in list(g.objects(member)):
                if isinstance(node, BNode):
                    g.remove((node, None, None))
            g.remove((member, None, None))
            g.remove((None, None, member))

    return change


def move(old, new):
    """Give the member at position *old* the position *new*."""

    def change(number, g):
        member = member_at(g, old)
        if member is not None:
            g.set((member, SDO.position, Literal(new, datatype=XSD.integer)))

    return change


@pytest.mark.parametrize("position", [1, 2, 3])
def test_missing_position(position):
    server = Server(graph_with(5), change_page=drop_member(position))
    with pytest.raises(ValueError, match=f"position {position} is missing"):
        graph_from_ldes(server.fetch, STREAM)


@pytest.mark.parametrize("old, new", [(2, 1), (3, 2)], ids=["same page", "two pages"])
def test_position_exists_twice(old, new):
    server = Server(graph_with(5), change_page=move(old, new))
    with pytest.raises(ValueError, match=f"position {new} exists twice"):
        graph_from_ldes(server.fetch, STREAM)


def test_position_below_one():
    # The member at 0 would otherwise be skipped as already read.
    server = Server(graph_with(1), change_page=move(1, 0))
    with pytest.raises(ValueError, match="position must be at least 1, got 0"):
        graph_from_ldes(server.fetch, STREAM)


@pytest.mark.parametrize("change", [drop_member(4), move(4, 3)], ids=["missing", "twice"])
def test_error_while_continuing_changes_nothing(change):
    graph = graph_with(3)
    server = Server(graph)
    reader = LdesReader(server.fetch, STREAM)
    reader.update()
    graph.add([item(3)], author="alice")
    graph.add([item(4)], author="alice")

    server.change_page = change
    with pytest.raises(ValueError, match="position"):
        reader.update()
    assert reader.position == 3
    assert triples(reader.store) == {item(0), item(1), item(2)}

    # The same reader can try again once the stream is complete.
    server.change_page = None
    reader.update()
    assert triples(reader.store) == triples(graph.store)


@pytest.mark.parametrize("predicate", [SDO.position, CS.createdDate, CS.creatorName])
def test_member_without_a_required_value(predicate):
    server = Server(graph_with(1), change_page=lambda number, g: g.remove((None, predicate, None)))
    with pytest.raises(ValueError, match=f"exactly one <{re.escape(predicate)}>, got 0"):
        graph_from_ldes(server.fetch, STREAM)


def test_member_with_two_positions():
    def change(number, g):
        g.add((member_at(g, 1), SDO.position, Literal(2)))

    with pytest.raises(ValueError, match="exactly one .*position>, got 2"):
        graph_from_ldes(Server(graph_with(1), change_page=change).fetch, STREAM)


def test_statement_without_an_object():
    def change(number, g):
        for node in list(g.objects(None, CS.addition)):
            g.remove((node, URIRef("http://www.w3.org/1999/02/22-rdf-syntax-ns#object"), None))

    with pytest.raises(ValueError, match="exactly one .*object>, got 0"):
        graph_from_ldes(Server(graph_with(1), change_page=change).fetch, STREAM)


def test_page_that_links_back():
    def change(number, g):
        if number == 2:
            relation = BNode()
            g.add((URIRef(f"{STREAM}?page=2"), TREE.relation, relation))
            g.add((relation, TREE.node, URIRef(STREAM)))

    with pytest.raises(ValueError, match="links back"):
        graph_from_ldes(Server(graph_with(3), change_page=change).fetch, STREAM)


def test_page_with_two_next_pages():
    def change(number, g):
        relation = BNode()
        g.add((URIRef(f"{STREAM}?page=1"), TREE.relation, relation))
        g.add((relation, TREE.node, URIRef(f"{STREAM}?page=9")))

    with pytest.raises(ValueError, match="more than one next page"):
        graph_from_ldes(Server(graph_with(2), change_page=change).fetch, STREAM)


def test_error_of_fetch_is_passed_on():
    graph = graph_with(3)
    server = Server(graph)

    def fetch(url):
        if "page=2" in url:
            raise ConnectionError("server is gone")
        return server.fetch(url)

    reader = LdesReader(fetch, STREAM)
    with pytest.raises(ConnectionError):
        reader.update()
    assert reader.position == 0
    assert len(reader.store) == 0


# --- pages with missing lines -----------------------------------------


def drop(predicate, number=1):
    """Remove every line with *predicate* from page *number*."""

    def change(page_number, g):
        if page_number == number:
            g.remove((None, predicate, None))

    return change


def test_member_without_any_change():
    def change(number, g):
        for node in list(g.objects(None, CS.addition)):
            g.remove((node, None, None))
        g.remove((None, CS.addition, None))

    with pytest.raises(ValueError, match="neither adds nor removes"):
        graph_from_ldes(Server(graph_with(5), change_page=change).fetch, STREAM)


def test_member_without_one_of_its_links():
    # The update still has its removal, so only the left over statement shows it.
    graph = graph_with(1)
    graph.update(item(0), item(1), author="alice")

    def change(number, g):
        member = member_at(g, 2)
        if member is not None:
            g.remove((member, CS.addition, None))

    with pytest.raises(ValueError, match="statement that belongs to no member"):
        graph_from_ldes(Server(graph, change_page=change).fetch, STREAM)


def test_last_member_is_not_listed():
    # No position after it could show the gap.
    server = Server(graph_with(5), change_page=drop(TREE.member, number=3))
    with pytest.raises(ValueError, match="statement that belongs to no member"):
        graph_from_ldes(server.fetch, STREAM)


@pytest.mark.parametrize("number", [1, 2])
@pytest.mark.parametrize(
    "data", [b"", b"<http://example.org/s> <http://example.org/p> <http://example.org/o> .\n"]
)
def test_page_that_is_not_part_of_a_stream(number, data):
    server = Server(graph_with(5))

    def fetch(url):
        page = server.fetch(url)
        return data if len(server.requests) == number else page

    reader = LdesReader(fetch, STREAM)
    with pytest.raises(ValueError, match="not a page of an LDES stream"):
        reader.update()
    assert reader.position == 0
    assert len(reader.store) == 0


@pytest.mark.parametrize("missing", ["type", "view"])
def test_page_with_an_incomplete_head(missing):
    def change(number, g):
        if missing == "type":
            g.remove((None, RDF.type, LDES.EventStream))
        else:
            g.remove((None, TREE.view, None))

    with pytest.raises(ValueError, match="not a page of an LDES stream"):
        graph_from_ldes(Server(graph_with(1), change_page=change).fetch, STREAM)


# --- changesets that do not fit the graph -----------------------------


def history_of(*changes):
    """A graph with a history that was never checked against a store."""
    changesets = [
        Changeset.create(added=added, removed=removed, author="alice") for added, removed in changes
    ]
    return KnowledgeGraph(InMemoryGraphStore(), history=changesets)


@pytest.mark.parametrize(
    "changes, message",
    [
        ([([item(0)], []), ([], [item(1)])], "removes a triple that is not in the graph"),
        ([([item(0)], []), ([item(0)], [])], "adds a triple that is already in the graph"),
        (
            [([item(0)], []), ([], [item(0)]), ([], [item(0)])],
            "removes a triple that is not in the graph",
        ),
    ],
    ids=["remove missing", "add twice", "remove twice"],
)
def test_changeset_that_does_not_fit(changes, message):
    reader = LdesReader(Server(history_of(*changes)).fetch, STREAM)
    with pytest.raises(ValueError, match=f"position {len(changes)} {message}"):
        reader.update()
    assert reader.position == 0
    assert len(reader.store) == 0


def test_changeset_that_does_not_fit_while_continuing():
    changes = [([item(0)], [])]
    server = Server(history_of(*changes))
    reader = LdesReader(server.fetch, STREAM)
    first = reader.update()

    good = Changeset.create(added=[item(1)], removed=[item(0)], author="alice")
    bad = Changeset.create(removed=[item(0)], author="alice")
    server.graph = KnowledgeGraph(InMemoryGraphStore(), history=[*first, good, bad])
    with pytest.raises(ValueError, match="position 3 removes a triple"):
        reader.update()
    assert reader.position == 1
    assert triples(reader.store) == {item(0)}


# --- the server starts again with a new history -----------------------


@pytest.mark.parametrize(
    "before, after, page_size",
    [(3, 5, 2), (3, 3, 2), (2, 5, 2), (3, 1, 2), (3, 0, 2), (3, 5, 10), (3, 1, 10), (3, 0, 10)],
    ids=[
        "longer",
        "same length",
        "after a full page",
        "page gone",
        "empty, page gone",
        "one page",
        "shorter",
        "empty",
    ],
)
def test_history_was_replaced(before, after, page_size):
    server = Server(graph_with(before), page_size=page_size)
    reader = LdesReader(server.fetch, STREAM)
    reader.update()
    old = triples(reader.store)

    server.graph = graph_with(after)
    with pytest.raises(ValueError, match="history of the stream was replaced"):
        reader.update()
    assert reader.position == before
    assert triples(reader.store) == old


def test_error_of_fetch_on_update_is_passed_on():
    server = Server(graph_with(3))
    down = False

    def fetch(url):
        if down:
            raise ConnectionError("server is gone")
        return server.fetch(url)

    reader = LdesReader(fetch, STREAM)
    reader.update()
    old = triples(reader.store)
    down = True
    with pytest.raises(ConnectionError):
        reader.update()
    assert reader.position == 3
    assert triples(reader.store) == old


# --- open files -------------------------------------------------------


def test_open_files_are_read_and_closed():
    graph = graph_with(3)
    server = Server(graph)
    files = []

    def fetch(url):
        files.append(io.BytesIO(server.fetch(url)))
        return files[-1]

    assert triples(graph_from_ldes(fetch, STREAM)) == triples(graph.store)
    assert [file.closed for file in files] == [True, True]


def test_open_file_is_closed_when_the_page_is_invalid():
    file = io.BytesIO(b"<html>")
    with pytest.raises(SyntaxError):
        graph_from_ldes(lambda url: file, STREAM)
    assert file.closed
