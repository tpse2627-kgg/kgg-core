"""Read N-Triples into rdflib terms.

rdflib has a parser of its own, but it fails on IRIs with a non-breaking space and changes
some literals, e.g. ``"2026-12-18Z"^^xsd:date`` loses its timezone.
"""

from __future__ import annotations

import re
from collections.abc import Iterator

from rdflib import BNode, Literal, URIRef

__all__ = ["NTriple", "parse_ntriples"]

NTriple = tuple[URIRef | BNode, URIRef, URIRef | BNode | Literal]

_IRI = r'<([^\x00-\x20<>"{}|^`]*)>'
_BLANK = r"_:([\w:](?:[\w:.\-\xb7]*[\w:\-\xb7])?)"
_LITERAL = (
    r'"([^"\\\r\n]*(?:\\.[^"\\\r\n]*)*)"'
    rf"(?:@([a-zA-Z]+(?:-[a-zA-Z0-9]+)*)|\^\^[ \t]*{_IRI})?"
)
_LINE = re.compile(
    rf"[ \t]*(?:(?:{_IRI}|{_BLANK})[ \t]*{_IRI}[ \t]*(?:{_IRI}|{_BLANK}|{_LITERAL})[ \t]*\."
    r"[ \t]*)?(?:#.*)?",
    re.DOTALL,
)
_ESCAPE = re.compile(r"\\(?:u([0-9A-Fa-f]{4})|U([0-9A-Fa-f]{8})|(.))", re.DOTALL)
_CHARACTERS = {"t": "\t", "b": "\b", "n": "\n", "r": "\r", "f": "\f", '"': '"', "'": "'"}
_CHARACTERS["\\"] = "\\"


def parse_ntriples(data: bytes | str) -> Iterator[NTriple]:
    """Yield the triples of an N-Triples document in their order.

    The terms are not checked any further; :class:`~kgg_core.model.Triple` does that.

    Raises:
        SyntaxError: if a line is not valid N-Triples. The message has its number.
            Triples as terms and text directions (RDF 1.2) are not supported.
    """
    text = data if isinstance(data, str) else _decode(data)
    # Not splitlines(): it also splits at characters like U+2028, which a literal may contain.
    for number, line in enumerate(re.split(r"\r\n|\r|\n", text), start=1):
        match = _LINE.fullmatch(line)
        try:
            if match is None:
                raise ValueError("not valid or not supported N-Triples")
            if match[3] is not None:
                yield _terms(*match.groups())
        except (ValueError, OverflowError) as error:
            raise SyntaxError(f"line {number}: {error}: {line[:200]}") from None


def _decode(data: bytes) -> str:
    try:
        return data.decode()
    except UnicodeDecodeError as error:
        number = data.count(b"\n", 0, error.start) + 1
        raise SyntaxError(f"line {number}: not valid UTF-8") from None


def _terms(s_iri, s_blank, p_iri, o_iri, o_blank, text, language, datatype) -> NTriple:
    subject = BNode(s_blank) if s_iri is None else URIRef(_unescape_iri(s_iri))
    predicate = URIRef(_unescape_iri(p_iri))
    if o_iri is not None:
        return subject, predicate, URIRef(_unescape_iri(o_iri))
    if o_blank is not None:
        return subject, predicate, BNode(o_blank)
    if datatype is not None:
        datatype = URIRef(_unescape_iri(datatype))
    # normalize=False, or rdflib turns "2026-12-18Z"^^xsd:date into "2026-12-18".
    literal = Literal(_unescape(text), lang=language, datatype=datatype, normalize=False)
    return subject, predicate, literal


def _unescape(text: str) -> str:
    return _ESCAPE.sub(_character, text) if "\\" in text else text


def _unescape_iri(iri: str) -> str:
    # An IRI may only have \u and \U, "\n" is not allowed.
    if re.search(r"\\[^uU]", iri):
        raise ValueError("not a valid escape in an IRI")
    return _unescape(iri)


def _character(match: re.Match[str]) -> str:
    code = match[1] or match[2]
    if code:
        return chr(int(code, 16))
    if match[3] not in _CHARACTERS:
        raise ValueError(f"unknown escape \\{match[3]}")
    return _CHARACTERS[match[3]]
