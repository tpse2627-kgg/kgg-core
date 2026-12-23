import pytest
from rdflib import XSD, BNode, Graph, Literal, URIRef
from rdflib.compare import isomorphic

from kgg_core.ntriples import parse_ntriples

S, P = URIRef("http://example.org/s"), URIRef("http://example.org/p")


def parse_object(text):
    [(s, p, o)] = parse_ntriples(f"<{S}> <{P}> {text} .")
    assert (s, p) == (S, P)
    return o


@pytest.mark.parametrize(
    ("text", "term"),
    [
        ("<http://example.org/a\xa0b>", URIRef("http://example.org/a\xa0b")),
        ("<http://example.org/\\u00E9\\U0001F600>", URIRef("http://example.org/é😀")),
        ("_:b0.1-x", BNode("b0.1-x")),
        ('""', Literal("")),
        ('"a \\"b\\" \\\\u0041 \\\\"', Literal('a "b" \\u0041 \\')),
        ('"\\t\\b\\n\\r\\f\\\'\\u0041\\U0001F600"', Literal("\t\b\n\r\f'A😀")),
        ('"raw \t \x0b \x00 \u2028 \x85 \ufeff"', Literal("raw \t \x0b \x00 \u2028 \x85 \ufeff")),
        ('"Alice"@en-US', Literal("Alice", lang="en-US")),
    ],
)
def test_terms(text, term):
    assert parse_object(text) == term


def test_typed_literals_keep_their_text():
    literal = parse_object(f'"2026-12-18Z"^^<{XSD.date}>')
    assert (str(literal), literal.datatype) == ("2026-12-18Z", XSD.date)


def test_whole_document():
    data = (
        "# a comment\r\n"
        "\n"
        f'<{S}><{P}>"no spaces".# comment\r'
        f"  _:a\t<{P}>  _:a  .  \n"
        f'<{S}> <{P}> "# not a comment" .'
    )
    expected = [(S, P, Literal("no spaces")), (BNode("a"), P, BNode("a"))]
    expected.append((S, P, Literal("# not a comment")))
    assert list(parse_ntriples(data)) == expected
    assert list(parse_ntriples(data.encode())) == expected
    assert list(parse_ntriples(b"")) == []


def test_reads_what_rdflib_writes():
    graph = Graph()
    for text in ("", '"', "\\", "\n\r\t", "é😀", "\\u0041", "a\\"):
        graph.add((S, P, Literal(text)))
        graph.add((BNode(), P, Literal(text, lang="en")))
    read = Graph()
    for triple in parse_ntriples(graph.serialize(format="nt")):
        read.add(triple)
    assert isomorphic(read, graph)


@pytest.mark.parametrize(
    "line",
    [
        "<http://example.org/s> <http://example.org/p> <http://example.org/o>",
        "<http://example.org/s> <http://example.org/p> .",
        "<http://example.org/s> <http://example.org/p> <a b> .",
        "<http://example.org/s> <http://example.org/p> <a\\n> .",
        '<http://example.org/s> <http://example.org/p> "a .',
        '<http://example.org/s> <http://example.org/p> "a\\x" .',
        '<http://example.org/s> <http://example.org/p> "\\uD8" .',
        '<http://example.org/s> <http://example.org/p> "\\UFFFFFFFF" .',
        '<http://example.org/s> <http://example.org/p> "a"@en--ltr .',
        '<http://example.org/s> <http://example.org/p> "a"@1 .',
        "<http://example.org/s> <http://example.org/p> <<( <a:s> <a:p> <a:o> )>> .",
        '"s" <http://example.org/p> "o" .',
        "<http://example.org/s> _:p <http://example.org/o> .",
        "<!DOCTYPE html>",
    ],
)
def test_lines_that_are_not_valid_raise(line):
    with pytest.raises(SyntaxError, match="^line 2: "):
        list(parse_ntriples(f"# comment\n{line}\n"))


def test_text_that_is_not_utf8_raises():
    with pytest.raises(SyntaxError, match="^line 2: not valid UTF-8"):
        list(parse_ntriples(b'# comment\n<urn:s> <urn:p> "\xff" .'))
