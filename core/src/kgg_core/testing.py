"""Shared contract tests for :class:`~kgg_core.store.GraphStore` implementations.

Every store must pass the same tests, so kgg-core and kgg-django agree on what
a store does. To test a store, mix :class:`GraphStoreContract` into a
:class:`unittest.TestCase` (or a Django ``SimpleTestCase``/``TestCase``) and
implement :meth:`~GraphStoreContract.make_store`::

    class InMemoryGraphStoreTest(GraphStoreContract, unittest.TestCase):
        def make_store(self):
            return InMemoryGraphStore()

pytest and Django's test runner both pick the tests up. Each test calls
``make_store()`` once and expects a new, empty store.
"""

from __future__ import annotations

import logging
from unittest import mock

from rdflib import Literal, URIRef

from kgg_core.model import Changeset, Triple
from kgg_core.store import GraphStore

__all__ = [
    "AGE",
    "ALICE",
    "ALICE_AGE",
    "ALICE_KNOWS_BOB",
    "ALICE_KNOWS_CAROL",
    "ALICE_NAME",
    "ALL",
    "BOB",
    "BOB_KNOWS_CAROL",
    "CAROL",
    "KNOWS",
    "NAME",
    "GraphStoreContract",
]

_EX = "http://example.org/"
_XSD = "http://www.w3.org/2001/XMLSchema#"

# Values that a store could change: small and large ones, and ones that are not valid.
_WHOLE_NUMBERS = f"05 +5 -0 -7 300 36028797018963967 {'9' * 30} 5.0 abc".split()
_FLOATS = "10 -0 0.1 1.50 0.001 0.0001 1e6 1e7 16777217 1.17549435e-38 1e39 INF NaN inf".split()
_FLOATS += "5e-324 7.174648137343064e-43 1.7976931348623157e308".split()
_TIMES = ("", ".000", ".5", ".123456", ".1234567890")
_ZONES = ("Z", "+00:00", "-00:00", "+05:30", "-14:00")
_VALUES = {
    "integer": ("05", "-0", "36028797018963968", "9223372036854775807", "-9223372036854775808"),
    **dict.fromkeys(("int", "long", "byte", "unsignedInt", "negativeInteger"), _WHOLE_NUMBERS),
    "decimal": ("1", "1.50", "-.5", "0.0", "100", "9" * 30, "0." + "1" * 30 + "0", "1e1"),
    **dict.fromkeys(("float", "double"), _FLOATS),
    "boolean": ("1", "0", "true", "yes"),
    "dateTime": [f"2026-01-31T24:00:00{t}{z}" for t in _TIMES for z in ("", *_ZONES)],
    "dateTimeStamp": [f"0001-01-01T00:00:00{t}{z}" for t in _TIMES for z in _ZONES],
    "date": ("2026-02-30", "2026-01-01-00:00", "-0044-03-15", "12026-01-01Z", "2026"),
    "time": ("10:00:00.500",),
    "duration": ("PT60M",),
    "gYear": ("2026-00:00",),
    "anyURI": ("a b",),
}

ALICE = URIRef(_EX + "alice")
BOB = URIRef(_EX + "bob")
CAROL = URIRef(_EX + "carol")
KNOWS = URIRef(_EX + "knows")
NAME = URIRef(_EX + "name")
AGE = URIRef(_EX + "age")

ALICE_KNOWS_BOB = Triple(ALICE, KNOWS, BOB)
ALICE_KNOWS_CAROL = Triple(ALICE, KNOWS, CAROL)
BOB_KNOWS_CAROL = Triple(BOB, KNOWS, CAROL)
ALICE_NAME = Triple(ALICE, NAME, Literal("Alice", lang="en"))
ALICE_AGE = Triple(ALICE, AGE, Literal("42", datatype=URIRef(_XSD + "integer")))

ALL = {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, BOB_KNOWS_CAROL, ALICE_NAME, ALICE_AGE}


class GraphStoreContract:
    """Tests every :class:`~kgg_core.store.GraphStore` must pass.

    Meant to be mixed into a ``unittest.TestCase``; it uses its ``assert*``
    methods. The name does not start with ``Test`` so pytest does not collect
    the mixin on its own.
    """

    def make_store(self) -> GraphStore:
        """Return a new, empty store of the implementation under test."""
        raise NotImplementedError("implement make_store() to return a new, empty store")

    def filled_store(self) -> GraphStore:
        store = self.make_store()
        store.add(ALL)
        return store

    # --- add, remove, len, contains ------------------------------------

    def test_new_store_is_empty(self):
        store = self.make_store()
        self.assertEqual(len(store), 0)
        self.assertEqual(list(store.triples()), [])
        self.assertNotIn(ALICE_KNOWS_BOB, store)

    def test_add_returns_number_of_new_triples(self):
        store = self.make_store()
        self.assertEqual(store.add([ALICE_KNOWS_BOB, BOB_KNOWS_CAROL]), 2)
        self.assertEqual(len(store), 2)
        self.assertIn(ALICE_KNOWS_BOB, store)
        self.assertIn(BOB_KNOWS_CAROL, store)

    def test_adding_a_duplicate_changes_nothing(self):
        store = self.make_store()
        store.add([ALICE_KNOWS_BOB])
        self.assertEqual(store.add([ALICE_KNOWS_BOB]), 0)
        self.assertEqual(store.add([ALICE_KNOWS_CAROL, ALICE_KNOWS_CAROL]), 1)
        self.assertEqual(len(store), 2)

    def test_add_nothing(self):
        store = self.make_store()
        self.assertEqual(store.add([]), 0)
        self.assertEqual(len(store), 0)

    def test_add_accepts_a_generator(self):
        store = self.make_store()
        self.assertEqual(store.add(t for t in ALL), len(ALL))

    def test_remove_returns_number_of_removed_triples(self):
        store = self.filled_store()
        self.assertEqual(store.remove([ALICE_KNOWS_BOB, ALICE_NAME]), 2)
        self.assertEqual(len(store), len(ALL) - 2)
        self.assertNotIn(ALICE_KNOWS_BOB, store)
        self.assertNotIn(ALICE_NAME, store)

    def test_removing_a_missing_triple_changes_nothing(self):
        store = self.make_store()
        store.add([ALICE_KNOWS_BOB])
        self.assertEqual(store.remove([BOB_KNOWS_CAROL]), 0)
        self.assertEqual(store.remove([ALICE_KNOWS_BOB, BOB_KNOWS_CAROL]), 1)
        self.assertEqual(store.remove([ALICE_KNOWS_BOB]), 0)
        self.assertEqual(len(store), 0)

    def test_only_triples_are_accepted(self):
        store = self.make_store()
        with self.assertRaises(TypeError):
            store.add([(ALICE, KNOWS, BOB)])
        with self.assertRaises(TypeError):
            store.remove([(ALICE, KNOWS, BOB)])
        self.assertEqual(len(store), 0)
        self.assertNotIn((ALICE, KNOWS, BOB), store)

    def test_pattern_terms_must_be_rdflib_terms(self):
        store = self.filled_store()
        with self.assertRaises(TypeError):
            list(store.triples(subject=str(ALICE)))
        with self.assertRaises(TypeError):
            list(store.triples(predicate=str(KNOWS)))
        with self.assertRaises(TypeError):
            list(store.triples(object="Alice"))

    def test_empty_store_is_truthy(self):
        self.assertTrue(self.make_store())

    # --- pattern queries -----------------------------------------------

    def assertMatches(self, store, expected, **pattern):
        self.assertEqual(set(store.triples(**pattern)), set(expected), pattern)

    def test_triples_without_pattern_returns_everything(self):
        self.assertMatches(self.filled_store(), ALL)

    def test_triples_by_single_term(self):
        store = self.filled_store()
        self.assertMatches(
            store, {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, ALICE_NAME, ALICE_AGE}, subject=ALICE
        )
        self.assertMatches(
            store, {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL, BOB_KNOWS_CAROL}, predicate=KNOWS
        )
        self.assertMatches(store, {ALICE_KNOWS_CAROL, BOB_KNOWS_CAROL}, object=CAROL)

    def test_triples_by_several_terms(self):
        store = self.filled_store()
        self.assertMatches(
            store, {ALICE_KNOWS_BOB, ALICE_KNOWS_CAROL}, subject=ALICE, predicate=KNOWS
        )
        self.assertMatches(store, {BOB_KNOWS_CAROL}, subject=BOB, object=CAROL)
        self.assertMatches(store, {ALICE_KNOWS_BOB}, subject=ALICE, predicate=KNOWS, object=BOB)

    def test_triples_without_match(self):
        store = self.filled_store()
        self.assertMatches(store, set(), subject=CAROL)
        self.assertMatches(store, set(), subject=BOB, object=BOB)

    def test_triples_by_literal_object(self):
        store = self.filled_store()
        self.assertMatches(store, {ALICE_NAME}, object=Literal("Alice", lang="en"))
        self.assertMatches(store, set(), object=Literal("Alice"))
        self.assertMatches(store, set(), object=Literal("Alice", lang="de"))

    def test_xsd_string_pattern_matches_plain_literal(self):
        # RDF 1.1 treats "x"^^xsd:string and "x" as the same value. Triple
        # normalises xsd:string, so a query with either form must find it.
        store = self.make_store()
        xsd_string = URIRef(_XSD + "string")
        bob_name = Triple(BOB, NAME, Literal("Bob", datatype=xsd_string))
        store.add([bob_name])
        self.assertIn(Triple(BOB, NAME, Literal("Bob")), store)
        self.assertMatches(store, {bob_name}, object=Literal("Bob"))
        self.assertMatches(store, {bob_name}, object=Literal("Bob", datatype=xsd_string))

    def test_pattern_terms_must_be_valid(self):
        store = self.filled_store()
        for pattern in (
            {"subject": URIRef("not an iri")},
            {"predicate": URIRef("not an iri")},
            {"object": URIRef("not an iri")},
            {"object": Literal("x", datatype=URIRef("not an iri"))},
            {"subject": URIRef("http://example.org/%zz")},
            {"object": Literal("Alice", lang="en-a")},
        ):
            with self.subTest(**pattern), self.assertRaises(ValueError):
                list(store.triples(**pattern))

    def test_literals_round_trip(self):
        # rdflib normalises "042"^^xsd:integer to "42" and compares language
        # tags case-insensitively; a store must not break that, or a triple
        # read back would not match the one that was added.
        store = self.make_store()
        integer = URIRef(_XSD + "integer")
        odd_number = Triple(ALICE, AGE, Literal("042", datatype=integer))
        odd_lang = Triple(ALICE, NAME, Literal("Alice", lang="EN"))
        store.add([odd_number, odd_lang])
        self.assertIn(Triple(ALICE, AGE, Literal("42", datatype=integer)), store)
        self.assertIn(Triple(ALICE, NAME, Literal("Alice", lang="en")), store)
        self.assertEqual(set(store.triples()), {odd_number, odd_lang})
        self.assertEqual(store.remove(list(store.triples())), 2)

    def test_typed_literals_are_stored_in_canonical_form(self):
        # Fuseki stores "1.50"^^xsd:decimal as "1.5"; Triple does the same,
        # so both forms are one triple and a triple reads back as it was added.
        store = self.make_store()
        decimal = URIRef(_XSD + "decimal")
        written = Triple(ALICE, AGE, Literal("1.50", datatype=decimal))
        self.assertEqual(store.add([written]), 1)
        self.assertEqual(store.add([Triple(ALICE, AGE, Literal("1.5", datatype=decimal))]), 0)
        self.assertEqual(list(store.triples()), [written])
        self.assertEqual(str(written.object), "1.5")
        # rdflib spells "10.0e0"^^xsd:double as "10.0", so reading it back from a
        # store must not turn it into a second triple.
        double = Triple(ALICE, AGE, Literal(10.0))
        self.assertEqual(store.add([double]), 1)
        self.assertIn(double, set(store.triples()))
        self.assertEqual(len(store), 2)

    def test_literals_read_back_as_added(self):
        # A store may change the text of a value only as Triple does. Otherwise the
        # history shows another value than the graph, and the triple cannot be removed.
        store = self.make_store()
        # rdflib logs a warning for every value that is not valid.
        with mock.patch.object(logging.getLogger("rdflib.term"), "disabled", True):
            triples = {
                Triple(ALICE, AGE, Literal(text, datatype=URIRef(_XSD + name), normalize=False))
                for name, texts in _VALUES.items()
                for text in texts
            }
            store.add(triples)
            self.assertEqual(set(store.triples()), triples)
            self.assertEqual(store.remove(triples), len(triples))
        self.assertEqual(len(store), 0)

    def test_iris_read_back_as_added(self):
        paths = ("", "a\xa0b", "Größe/😀", "a%2F%C3%A4", "/a//b", "a?b=/../c#d/.", "(a)&'b'$;*,!")
        iris = [URIRef(_EX + path) for path in paths]
        iris += [URIRef(iri) for iri in ("http://EXAMPLE.org:80", "urn:x:A", "a:b//c")]
        triples = {Triple(iri, iri, iri) for iri in iris}
        triples |= {Triple(ALICE, AGE, Literal("1", datatype=iri)) for iri in iris}
        store = self.make_store()
        store.add(triples)
        self.assertEqual(set(store.triples()), triples)
        self.assertEqual(store.remove(triples), len(triples))

    def test_text_reads_back_as_added(self):
        texts = ["", '"', "'", "\\u0041", "a ", "a\r\nb\tc", "Größe\xa0😀"]
        texts += ["\0\x08\x0b\x7f\x85", "\u2028\ufeff\uffff", "${x} ?y #z", '" . } ; DROP ALL ; {']
        texts += ["\\u0022 . } ; DROP ALL ; {", "\\", "\\\\u0022"]
        triples = {Triple(ALICE, NAME, Literal(text)) for text in texts}
        triples |= {Triple(ALICE, NAME, Literal(text, lang="de")) for text in texts}
        store = self.make_store()
        store.add(triples)
        self.assertEqual(set(store.triples()), triples)
        self.assertEqual(store.remove(triples), len(triples))

    def test_same_value_with_another_datatype_is_another_triple(self):
        store = self.make_store()
        integer, whole = (
            Triple(ALICE, AGE, Literal("5", datatype=URIRef(_XSD + name)))
            for name in ("int", "integer")
        )
        store.add([integer, whole])
        self.assertEqual(len(store), 2)
        store.remove([whole])
        self.assertEqual(list(store.triples()), [integer])

    # --- writing while reading -----------------------------------------

    def test_remove_while_iterating(self):
        store = self.filled_store()
        self.assertEqual(store.remove(store.triples(subject=ALICE)), 4)
        self.assertEqual(set(store.triples()), {BOB_KNOWS_CAROL})

    def test_write_inside_a_loop_over_triples(self):
        store = self.filled_store()
        for triple in store.triples(predicate=KNOWS):
            store.remove([triple])
            store.add([Triple(triple.object, KNOWS, triple.subject)])
        self.assertMatches(
            store,
            {Triple(BOB, KNOWS, ALICE), Triple(CAROL, KNOWS, ALICE), Triple(CAROL, KNOWS, BOB)},
            predicate=KNOWS,
        )

    # --- apply ---------------------------------------------------------

    def test_apply_adds_and_removes(self):
        store = self.make_store()
        store.add([ALICE_KNOWS_BOB])
        changeset = Changeset.create(
            added=[ALICE_KNOWS_CAROL], removed=[ALICE_KNOWS_BOB], author="test"
        )
        effective = store.apply(changeset)
        self.assertEqual(set(store.triples()), {ALICE_KNOWS_CAROL})
        self.assertEqual(effective, changeset)

    def test_apply_returns_only_what_changed(self):
        store = self.make_store()
        store.add([ALICE_KNOWS_BOB])
        changeset = Changeset.create(
            added=[ALICE_KNOWS_BOB, ALICE_NAME],
            removed=[BOB_KNOWS_CAROL],
            author="test",
            source="unit test",
        )
        effective = store.apply(changeset)
        self.assertEqual(effective.added, {ALICE_NAME})
        self.assertEqual(effective.removed, frozenset())
        self.assertEqual(
            (effective.id, effective.author, effective.timestamp, effective.source),
            (changeset.id, changeset.author, changeset.timestamp, changeset.source),
        )
        self.assertEqual(set(store.triples()), {ALICE_KNOWS_BOB, ALICE_NAME})

    def test_apply_without_effect_returns_an_empty_changeset(self):
        store = self.filled_store()
        nothing = store.apply(Changeset.create(added=[ALICE_KNOWS_BOB], author="test"))
        self.assertTrue(nothing.is_empty)
        empty = Changeset.create(author="test", source="unit test")
        self.assertEqual(store.apply(empty), empty)
        self.assertEqual(set(store.triples()), ALL)
