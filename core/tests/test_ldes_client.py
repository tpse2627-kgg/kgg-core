import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from urllib.error import HTTPError

import pytest
from rdflib import Literal, URIRef

from kgg_core import InMemoryGraphStore, KnowledgeGraph, Triple
from kgg_core.ldes_client import main, new_lines, open_stream
from kgg_core.testing import ALICE_AGE, ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME


@pytest.fixture
def server():
    """A web server with GET /ldes and GET /triples, like kgg-django. ``graph`` is its graph."""

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            http.requests.append(self.path)
            path, _, page = self.path.partition("?page=")
            if path == "/missing" or (page == "2" and http.redirect):
                self.send_response(404 if path == "/missing" else 302)
                self.send_header("Location", http.redirect or "")
                self.end_headers()
                return
            if path == "/triples":
                body = json.dumps([triple.n3() for triple in http.graph.store.triples()]).encode()
            else:
                stream = URIRef(http.next_host + path)
                graph_iri = URIRef(http.address + "/triples")
                body = http.graph.ldes_page(
                    int(page), stream_iri=stream, graph_iri=graph_iri, page_size=2
                ).serialize(format="nt", encoding="utf-8")
            self.send_response(200)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    with HTTPServer(("127.0.0.1", 0), Handler) as http:
        http.address = http.next_host = f"http://127.0.0.1:{http.server_port}"
        http.graph = KnowledgeGraph(InMemoryGraphStore())
        http.requests, http.redirect = [], None
        threading.Thread(target=http.serve_forever, daemon=True).start()
        yield http
        http.shutdown()


def test_start_shows_both_numbers_but_not_every_old_change(server):
    for triple in (ALICE_AGE, ALICE_NAME, ALICE_KNOWS_BOB):
        server.graph.add([triple], author="alice")
    stream = f"{server.address}/ldes"

    lines = list(new_lines(open_stream(stream), stream, first=True))

    assert lines == [
        "read 3 changes",
        "3 triples from the stream, 3 from GET /triples",
    ]


def test_add_update_and_delete_show_up_without_a_restart(server):
    stream = f"{server.address}/ldes"
    reader = open_stream(stream)
    assert list(new_lines(reader, stream, first=True)) == [
        "read 0 changes",
        "0 triples from the stream, 0 from GET /triples",
    ]

    added = server.graph.add([ALICE_KNOWS_BOB], author="alice")
    assert list(new_lines(reader, stream)) == [
        f"{added.timestamp.astimezone():%H:%M:%S} alice: 1 added, 0 removed",
        f"  + {ALICE_KNOWS_BOB.n3()}",
        "1 triples from the stream, 1 from GET /triples",
    ]

    server.graph.update(ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, author="bob")
    assert list(new_lines(reader, stream))[1:] == [
        f"  - {ALICE_KNOWS_BOB.n3()}",
        f"  + {ALICE_KNOWS_CAROL.n3()}",
        "1 triples from the stream, 1 from GET /triples",
    ]

    server.graph.delete([ALICE_KNOWS_CAROL], author="alice")
    assert list(new_lines(reader, stream))[1:] == [
        f"  - {ALICE_KNOWS_CAROL.n3()}",
        "0 triples from the stream, 0 from GET /triples",
    ]

    assert list(new_lines(reader, stream)) == []


def test_large_change_is_cut_off(server):
    stream = f"{server.address}/ldes"
    reader = open_stream(stream)
    people = [
        Triple(URIRef(f"http://example.org/{i}"), ALICE_NAME.predicate, ALICE_NAME.object)
        for i in range(25)
    ]
    server.graph.add(people, author="alice")

    lines = list(new_lines(reader, stream))

    assert sum(line.startswith("  + ") for line in lines) == 10
    assert "  ... and 15 more" in lines


def test_text_with_a_line_break_stays_on_one_line(server):
    stream = f"{server.address}/ldes"
    reader = open_stream(stream)
    server.graph.add(
        [Triple(ALICE_NAME.subject, ALICE_NAME.predicate, Literal("a\nb"))], author="alice"
    )

    lines = list(new_lines(reader, stream))

    assert len(lines) == 3
    assert not any("\n" in line for line in lines)


def test_address_that_is_not_a_stream_stops_with_a_message(server, monkeypatch):
    server.graph.add([ALICE_NAME], author="alice")
    monkeypatch.setattr("sys.argv", ["ldes_client", f"{server.address}/triples"])

    with pytest.raises(SystemExit, match="cannot follow the stream"):
        main()


def test_next_page_on_another_server_is_not_loaded(server):
    for triple in (ALICE_AGE, ALICE_NAME):
        server.graph.add([triple], author="alice")
    server.next_host = "http://example.org"
    stream = f"{server.address}/ldes"

    with pytest.raises(ValueError, match="example.org"):
        list(new_lines(open_stream(stream), stream, first=True))


def test_wrong_address_stops_with_a_message(server, monkeypatch):
    monkeypatch.setattr("sys.argv", ["ldes_client", f"{server.address}/missing"])

    with pytest.raises(SystemExit, match="404"):
        main()


def test_redirect_to_another_address_is_not_followed(server):
    for triple in (ALICE_AGE, ALICE_NAME):
        server.graph.add([triple], author="alice")
    server.redirect = f"{server.address}/secret"
    stream = f"{server.address}/ldes"

    with pytest.raises(HTTPError, match="302"):
        list(new_lines(open_stream(stream), stream, first=True))
    assert "/secret" not in server.requests
