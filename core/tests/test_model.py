import copy
import pickle
import uuid
from dataclasses import FrozenInstanceError
from datetime import UTC, datetime, timedelta, timezone

import pytest
from rdflib import BNode, Literal, URIRef

from kgg_core import Changeset, Triple

EX = "http://example.org/"
XSD_STRING = "http://www.w3.org/2001/XMLSchema#string"
XSD_INTEGER = URIRef("http://www.w3.org/2001/XMLSchema#integer")
XSD_DECIMAL = URIRef("http://www.w3.org/2001/XMLSchema#decimal")
ALICE = URIRef(EX + "alice")
BOB = URIRef(EX + "bob")
KNOWS = URIRef(EX + "knows")
NAME = URIRef(EX + "name")


def knows(a=ALICE, b=BOB):
    return Triple(a, KNOWS, b)


# --- Triple -----------------------------------------------------------------


def test_triple_with_iri_and_literal_objects():
    assert knows().object == BOB
    assert Triple(ALICE, NAME, Literal("Alice", lang="en")).object.language == "en"


def test_triple_is_immutable():
    with pytest.raises(FrozenInstanceError):
        knows().subject = BOB


def test_equal_triples_are_equal_and_hash_the_same():
    assert knows() == knows()
    assert len({knows(), knows(), knows(BOB, ALICE)}) == 2


def test_literals_with_different_datatypes_are_different_triples():
    plain = Triple(ALICE, NAME, Literal("1"))
    typed = Triple(ALICE, NAME, Literal("1", datatype=XSD_INTEGER))
    assert plain != typed


@pytest.mark.parametrize(
    ("subject", "predicate", "obj"),
    [
        (BNode(), KNOWS, BOB),
        (Literal("alice"), KNOWS, BOB),
        ("http://example.org/alice", KNOWS, BOB),
        (ALICE, BNode(), BOB),
        (ALICE, Literal("knows"), BOB),
        (ALICE, KNOWS, BNode()),
        (ALICE, KNOWS, "bob"),
        (ALICE, KNOWS, None),
    ],
)
def test_triple_rejects_wrong_term_types(subject, predicate, obj):
    with pytest.raises(TypeError):
        Triple(subject, predicate, obj)


@pytest.mark.parametrize(
    "iri",
    ["alice", "http://example.org/a b", "http://example.org/<a>", "", "http://example.org/a\nb"],
)
def test_triple_rejects_invalid_iris(iri):
    with pytest.raises(ValueError):
        Triple(URIRef(iri), KNOWS, BOB)
    with pytest.raises(ValueError):
        Triple(ALICE, KNOWS, URIRef(iri))


def test_triple_accepts_non_http_iris():
    Triple(URIRef("urn:uuid:" + str(uuid.uuid4())), KNOWS, URIRef("mailto:bob@example.org"))


def test_tuple_round_trip():
    triple = knows()
    assert triple.as_tuple() == (ALICE, KNOWS, BOB)
    assert Triple.from_tuple(triple.as_tuple()) == triple


def test_n3():
    assert knows().n3() == f"<{EX}alice> <{EX}knows> <{EX}bob> ."


# --- Changeset --------------------------------------------------------------


def test_create_fills_id_and_utc_timestamp():
    before = datetime.now(UTC)
    changeset = Changeset.create(added=[knows()], author="mahdi", source="test")
    assert isinstance(changeset.id, uuid.UUID)
    assert before <= changeset.timestamp <= datetime.now(UTC)
    assert changeset.timestamp.utcoffset() == timedelta(0)
    assert changeset.added == frozenset({knows()})
    assert changeset.removed == frozenset()
    assert changeset.source == "test"


def test_create_gives_unique_ids():
    assert Changeset.create(author="a").id != Changeset.create(author="a").id


def test_create_accepts_any_iterable_and_drops_duplicates():
    changeset = Changeset.create(added=(t for t in [knows(), knows()]), author="a")
    assert changeset.added == frozenset({knows()})


def test_update_is_one_changeset():
    old, new = knows(), knows(ALICE, ALICE)
    changeset = Changeset.create(removed=[old], added=[new], author="a")
    assert changeset.removed == {old}
    assert changeset.added == {new}


def test_empty_changeset_is_valid():
    assert Changeset.create(author="a").is_empty
    assert not Changeset.create(added=[knows()], author="a").is_empty
    assert not Changeset.create(removed=[knows()], author="a").is_empty


def test_triple_cannot_be_added_and_removed():
    with pytest.raises(ValueError, match="both added and removed"):
        Changeset.create(added=[knows()], removed=[knows()], author="a")


@pytest.mark.parametrize("author", ["", "   "])
def test_author_is_required(author):
    with pytest.raises(ValueError):
        Changeset.create(author=author)


def test_changeset_only_contains_triples():
    with pytest.raises(TypeError):
        Changeset.create(added=[(ALICE, KNOWS, BOB)], author="a")


def test_constructor_rebuilds_a_stored_changeset_in_utc():
    berlin = timezone(timedelta(hours=1))
    stamp = datetime(2026, 11, 26, 22, 0, tzinfo=berlin)
    changeset_id = uuid.uuid4()
    changeset = Changeset(changeset_id, [knows()], [], "a", stamp)
    assert changeset.id == changeset_id
    assert changeset.added == frozenset({knows()})
    assert changeset.timestamp == stamp
    assert changeset.timestamp.tzinfo == UTC
    assert changeset.source is None


def test_naive_timestamp_is_rejected():
    with pytest.raises(ValueError, match="timezone"):
        Changeset(uuid.uuid4(), [], [], "a", datetime(2026, 11, 26, 22, 0))


def test_id_must_be_a_uuid():
    with pytest.raises(TypeError):
        Changeset(str(uuid.uuid4()), [], [], "a", datetime.now(UTC))


def test_changeset_is_immutable_and_hashable():
    changeset = Changeset.create(added=[knows()], author="a")
    with pytest.raises(FrozenInstanceError):
        changeset.author = "b"
    assert changeset in {changeset}


@pytest.mark.parametrize(
    ("author", "timestamp"),
    [(None, datetime.now(UTC)), (42, datetime.now(UTC)), ("a", "2026-11-26"), ("a", None)],
)
def test_author_and_timestamp_types_are_checked(author, timestamp):
    with pytest.raises(TypeError):
        Changeset(uuid.uuid4(), [], [], author, timestamp)


def test_literal_datatype_iri_is_checked():
    with pytest.raises(ValueError, match="datatype"):
        Triple(ALICE, NAME, Literal("x", datatype="foo bar"))


@pytest.mark.parametrize("tag", ["a", "abcdefghij", "en-a"])
def test_invalid_language_tags_are_rejected(tag):
    with pytest.raises(ValueError, match="not a valid literal"):
        Triple(ALICE, NAME, Literal("Alice", lang=tag))


@pytest.mark.parametrize(
    "literal",
    [
        Literal("a\ud800"),
        Literal("a\ud800", lang="en"),
        Literal("a\ud800", datatype=XSD_INTEGER),
        Literal("a\ud800", datatype=XSD_STRING),
    ],
)
def test_text_pyoxigraph_cannot_encode_is_rejected(literal):
    # A lone surrogate, e.g. from json.loads('"\\ud800"') on LLM output.
    with pytest.raises(ValueError, match="not a valid literal"):
        Triple(ALICE, NAME, literal)


def test_valid_language_tags_are_accepted():
    Triple(ALICE, NAME, Literal("Alice", lang="de-DE"))
    Triple(ALICE, NAME, Literal("Alice", lang="zh-Hant-TW"))


@pytest.mark.parametrize(
    ("lexical", "datatype", "canonical"),
    [
        ("1.50", "decimal", "1.5"),
        ("1.0", "decimal", "1"),
        ("1e1", "float", "10"),
        ("10", "double", "10"),
        ("2026-01-01T00:00:00+00:00", "dateTime", "2026-01-01T00:00:00Z"),
        ("PT60M", "duration", "PT1H"),
        ("042", "integer", "42"),
        ("abc", "integer", "abc"),
    ],
)
def test_typed_literals_get_the_canonical_form_of_pyoxigraph(lexical, datatype, canonical):
    xsd = URIRef("http://www.w3.org/2001/XMLSchema#" + datatype)
    triple = Triple(ALICE, NAME, Literal(lexical, datatype=xsd))
    assert str(triple.object) == canonical
    assert triple.object.datatype == xsd


def test_language_tags_get_the_lowercase_form_of_pyoxigraph():
    triple = Triple(ALICE, NAME, Literal("Alice", lang="en-US"))
    assert triple.object.language == "en-us"


@pytest.mark.parametrize(
    "literal",
    [
        Literal(10.0),
        Literal(datetime(2026, 1, 1, tzinfo=UTC)),
        Literal("1.50", datatype=XSD_DECIMAL),
    ],
)
def test_copies_and_pickles_of_a_triple_are_equal(literal):
    # rdflib's own pickling drops normalize=False, so "10"^^xsd:double came
    # back as "10.0" and a copied changeset no longer matched the store.
    triple = Triple(ALICE, NAME, literal)
    for copied in (copy.deepcopy(triple), pickle.loads(pickle.dumps(triple))):
        assert copied == triple
        assert hash(copied) == hash(triple)
        assert str(copied.object) == str(triple.object)


def test_xsd_string_literal_equals_plain_literal():
    typed = Triple(ALICE, NAME, Literal("Alice", datatype=URIRef(XSD_STRING)))
    assert typed == Triple(ALICE, NAME, Literal("Alice"))
    assert typed.object.datatype is None


@pytest.mark.parametrize("char", ["\x7f", "\x85"])
def test_control_characters_in_iris_are_rejected(char):
    with pytest.raises(ValueError):
        Triple(URIRef(f"http://example.org/{char}"), NAME, ALICE)


def test_source_type_is_checked():
    with pytest.raises(TypeError, match="source"):
        Changeset.create(author="a", source=42)


def test_from_tuple_checks_the_terms():
    with pytest.raises(TypeError, match="subject"):
        Triple.from_tuple(("http://example.org/a", NAME, ALICE))


def test_changeset_with_only_removals_is_not_empty():
    cs = Changeset.create(removed=[Triple(ALICE, NAME, Literal("Alice"))], author="a")
    assert not cs.is_empty
