from pathlib import Path

import pytest
from pyshacl.errors import ReportableRuntimeError, ValidationFailure
from rdflib import RDF, RDFS, SH, XSD, Graph, Literal, Namespace, URIRef

from kgg_core import Changeset, InMemoryGraphStore, Triple, Violation, validate

DATA = Path(__file__).parent / "data" / "dblp"
SHAPES = DATA / "shapes.ttl"
DBLP = Namespace("https://dblp.org/rdf/schema#")
EX = Namespace("http://example.org/")

CODD = URIRef("https://dblp.org/rec/journals/cacm/Codd70")
KNUTH = URIRef("https://dblp.org/rec/journals/cacm/Knuth74")
CODD_TITLE = Triple(
    CODD, DBLP.title, Literal("A Relational Model of Data for Large Shared Data Banks.")
)
CODD_YEAR = Triple(CODD, DBLP.yearOfPublication, Literal("1970", datatype=XSD.gYear))


def title(text, article=CODD):
    return Triple(article, DBLP.title, Literal(text))


def year(text, datatype=XSD.gYear):
    return Triple(CODD, DBLP.yearOfPublication, Literal(text, datatype=datatype))


def dblp_store(*extra, without=()):
    """The dblp sample, plus *extra* and without the triples in *without*."""
    store = InMemoryGraphStore(
        Triple.from_tuple(t) for t in Graph().parse(DATA / "articles.ttl", format="turtle")
    )
    assert store.remove(without) == len(without)
    store.add(extra)
    return store


def check(store, added=(), removed=(), shapes=SHAPES):
    return validate(store, Changeset.create(added=added, removed=removed, author="alice"), shapes)


def summary(violations):
    return [(v.subject, v.predicate, v.value, v.rule) for v in violations]


def write_shapes(tmp_path, turtle):
    path = tmp_path / "shapes.ttl"
    path.write_text(
        "@prefix sh: <http://www.w3.org/ns/shacl#> .\n"
        "@prefix dblp: <https://dblp.org/rdf/schema#> .\n"
        "@prefix ex: <http://example.org/> .\n" + turtle,
        encoding="utf-8",
    )
    return path


TOO_MANY_TITLES = (CODD, DBLP.title, None, SH.MaxCountConstraintComponent)
NO_TITLE = (CODD, DBLP.title, None, SH.MinCountConstraintComponent)
NO_YEAR = (CODD, DBLP.yearOfPublication, None, SH.MinCountConstraintComponent)


# --- the rules on the dblp sample -------------------------------------------


def test_valid_article_has_no_violations():
    new = EX.article
    added = [
        Triple(new, RDF.type, DBLP.Article),
        title("A new article", new),
        Triple(new, DBLP.yearOfPublication, Literal("2026", datatype=XSD.gYear)),
    ]
    assert check(dblp_store(), added) == []


def test_new_article_without_a_year_is_a_violation():
    new = EX.article
    violations = check(dblp_store(), [Triple(new, RDF.type, DBLP.Article), title("New", new)])

    assert summary(violations) == [
        (new, DBLP.yearOfPublication, None, SH.MinCountConstraintComponent)
    ]


def test_removing_the_only_title_is_a_violation():
    assert summary(check(dblp_store(), removed=[CODD_TITLE])) == [NO_TITLE]


@pytest.mark.parametrize("datatype", [None, XSD.integer])
def test_year_with_the_wrong_datatype_is_a_violation(datatype):
    wrong = year("1970", datatype)
    violations = check(dblp_store(), [wrong], [CODD_YEAR])

    assert summary(violations) == [
        (CODD, DBLP.yearOfPublication, wrong.object, SH.DatatypeConstraintComponent)
    ]


def test_year_with_the_right_datatype_but_no_year_is_a_violation():
    wrong = year("abc")
    violations = check(dblp_store(), [wrong], [CODD_YEAR])

    assert summary(violations) == [
        (CODD, DBLP.yearOfPublication, wrong.object, SH.PatternConstraintComponent)
    ]


def test_second_title_is_a_violation():
    violations = check(dblp_store(), [title("Second")])

    assert violations == [
        Violation(
            subject=CODD,
            predicate=DBLP.title,
            value=None,
            rule=SH.MaxCountConstraintComponent,
            message=violations[0].message,
            new=(title("Second"),),
            existing=(CODD_TITLE,),
        )
    ]
    assert "More than 1 values" in violations[0].message


def test_two_titles_in_one_changeset_are_a_violation():
    store = dblp_store(without=[CODD_TITLE])
    assert summary(check(store, [title("One"), title("Two")])) == [TOO_MANY_TITLES]


def test_replacing_the_title_is_valid():
    assert check(dblp_store(), [title("Better")], [CODD_TITLE]) == []


def test_several_values_are_valid_without_a_limit():
    assert check(dblp_store(), [Triple(CODD, DBLP.authoredBy, EX.someone)]) == []


def test_all_violations_are_returned_in_a_fixed_order():
    violations = check(dblp_store(), [title("Second", KNUTH), title("Second")], [CODD_YEAR])

    assert summary(violations) == [
        TOO_MANY_TITLES,
        NO_YEAR,
        (KNUTH, DBLP.title, None, SH.MaxCountConstraintComponent),
    ]


# --- only what the changeset causes -----------------------------------------


def test_older_violation_is_not_reported():
    store = dblp_store(title("Second"))
    label = Triple(CODD, RDFS.label, Literal("Codd"))
    assert check(store, [label]) == []


def test_older_violation_is_not_reported_next_to_a_new_one():
    store = dblp_store(title("Second", KNUTH), title("Second"))
    assert summary(check(store, removed=[CODD_YEAR])) == [NO_YEAR]


def test_third_title_is_reported_although_two_were_there():
    store = dblp_store(title("Second"))
    assert summary(check(store, [title("Third")])) == [TOO_MANY_TITLES]


def test_replacing_both_of_two_titles_by_two_new_ones_is_reported():
    store = dblp_store(title("Second"))
    violations = check(store, [title("Third"), title("Fourth")], [CODD_TITLE, title("Second")])
    assert summary(violations) == [TOO_MANY_TITLES]


def test_removing_one_of_three_titles_is_not_reported():
    store = dblp_store(title("Second"), title("Third"))
    assert check(store, removed=[title("Third")]) == []


def test_fixing_one_rule_and_breaking_another_on_the_same_article():
    store = dblp_store(title("Second"))
    assert summary(check(store, removed=[title("Second"), CODD_YEAR])) == [NO_YEAR]


def test_fixing_one_rule_and_breaking_another_on_the_same_property():
    store = dblp_store(title("Second"))
    assert summary(check(store, removed=[title("Second"), CODD_TITLE])) == [NO_TITLE]


def test_replacing_one_wrong_value_by_another_is_reported():
    store = dblp_store(year("abc"), without=[CODD_YEAR])
    violations = check(store, [year("xyz")], [year("abc")])
    assert [v.value for v in violations] == [Literal("xyz", datatype=XSD.gYear)]


def test_fixing_a_violation_is_valid():
    assert check(dblp_store(title("Second")), removed=[title("Second")]) == []


def test_triples_that_change_nothing_are_not_reported():
    store = dblp_store(title("Second"))
    # The title is already there and the removed one is not.
    assert check(store, [title("Second")], [title("Missing")]) == []


def test_empty_changeset_has_no_violations():
    assert check(dblp_store(title("Second"))) == []


def test_violation_of_a_subject_that_is_not_in_the_changeset(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetClass dblp:Article ;"
        " sh:property [ sh:path dblp:authoredBy ; sh:class dblp:Person ] .",
    )
    author = URIRef("https://dblp.org/pid/c/EFCodd")
    person = Triple(author, RDF.type, DBLP.Person)
    store = dblp_store(person)

    assert summary(check(store, removed=[person], shapes=shapes)) == [
        (CODD, DBLP.authoredBy, author, SH.ClassConstraintComponent)
    ]


def test_older_violation_with_the_same_value_does_not_hide_a_new_one(tmp_path):
    shapes = write_shapes(tmp_path, "ex:S a sh:NodeShape ; sh:targetNode ex:a ; sh:closed true .")
    store = InMemoryGraphStore([Triple(EX.a, EX.old, EX.b)])

    assert summary(check(store, [Triple(EX.a, EX.new, EX.b)], shapes=shapes)) == [
        (EX.a, EX.new, EX.b, SH.ClosedConstraintComponent)
    ]


def test_the_check_does_not_change_the_graph():
    store = dblp_store()
    before = set(store.triples())

    assert check(store, [title("Second")], [CODD_YEAR])

    assert set(store.triples()) == before


# --- the triples that contradict each other ---------------------------------


def conflicts(violations):
    return [(v.new, v.existing) for v in violations]


def test_new_year_contradicts_the_existing_one():
    violations = check(dblp_store(), [year("2026")])
    # One violation, not one for each of the two triples.
    assert conflicts(violations) == [((year("2026"),), (CODD_YEAR,))]


def test_two_new_titles_contradict_each_other():
    store = dblp_store(without=[CODD_TITLE])
    violations = check(store, [title("Two"), title("One")])
    assert conflicts(violations) == [((title("One"), title("Two")), ())]


def test_added_triple_that_was_already_there_is_existing():
    violations = check(dblp_store(), [title("Second"), CODD_TITLE])
    assert conflicts(violations) == [((title("Second"),), (CODD_TITLE,))]


def test_removed_title_is_not_part_of_the_contradiction():
    store = dblp_store(title("Second"))
    violations = check(store, [title("Third")], [CODD_TITLE])
    assert conflicts(violations) == [((title("Third"),), (title("Second"),))]


def test_existing_titles_contradict_each_other_once_the_rule_applies():
    is_article = Triple(CODD, RDF.type, DBLP.Article)
    store = dblp_store(title("Second"), without=[is_article])
    violations = check(store, [is_article])
    assert conflicts(violations) == [((), (CODD_TITLE, title("Second")))]


def test_violation_of_another_rule_has_no_contradicting_triples():
    assert conflicts(check(dblp_store(), [year("abc")], [CODD_YEAR])) == [((), ())]


@pytest.mark.parametrize(("limit", "values"), [(0, "a"), (2, "abc")])
def test_too_many_values_without_a_limit_of_one_are_no_contradiction(tmp_path, limit, values):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetNode ex:a ;"
        f" sh:property [ sh:path ex:p ; sh:maxCount {limit} ] .",
    )
    added = [Triple(EX.a, EX.p, EX[value]) for value in values]
    violations = check(InMemoryGraphStore(), added, shapes=shapes)

    assert summary(violations) == [(EX.a, EX.p, None, SH.MaxCountConstraintComponent)]
    assert conflicts(violations) == [((), ())]


# --- the result -------------------------------------------------------------


def test_path_that_is_not_one_predicate_gives_no_predicate(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetNode ex:journal ;"
        " sh:property [ sh:path [ sh:inversePath ex:in ] ; sh:maxCount 1 ] .",
    )
    first, second = (Triple(s, EX["in"], EX.journal) for s in (EX.a, EX.b))

    violations = check(InMemoryGraphStore([first]), [second], shapes=shapes)

    assert summary(violations) == [(EX.journal, None, None, SH.MaxCountConstraintComponent)]
    assert conflicts(violations) == [((), ())]


def test_nested_shape_gives_one_violation(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetClass dblp:Article ;"
        " sh:property [ sh:path dblp:authoredBy ; sh:node ex:Named ] .\n"
        "ex:Named a sh:NodeShape ; sh:property [ sh:path ex:name ; sh:minCount 1 ] .",
    )
    added = [Triple(EX.a, RDF.type, DBLP.Article), Triple(EX.a, DBLP.authoredBy, EX.b)]

    assert summary(check(InMemoryGraphStore(), added, shapes=shapes)) == [
        (EX.a, DBLP.authoredBy, EX.b, SH.NodeConstraintComponent)
    ]


def test_message_of_the_shape_is_used(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetClass dblp:Article ; sh:property ["
        ' sh:path dblp:title ; sh:maxCount 1 ; sh:message "Only one title"@en, "Nur ein Titel"@de'
        " ] .",
    )
    (violation,) = check(dblp_store(), [title("Second")], shapes=shapes)
    assert violation.message == "Nur ein Titel / Only one title"


def test_two_shapes_with_the_same_rule_give_one_violation(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetNode ex:a ;"
        " sh:property [ sh:path ex:p ; sh:maxCount 0 ] , [ sh:path ex:p ; sh:maxCount 0 ] .",
    )
    assert summary(check(InMemoryGraphStore(), [Triple(EX.a, EX.p, EX.b)], shapes=shapes)) == [
        (EX.a, EX.p, None, SH.MaxCountConstraintComponent)
    ]


# --- the shapes file --------------------------------------------------------


def test_without_shapes_everything_is_valid(tmp_path):
    changeset = Changeset.create(added=[title("Second")], author="alice")

    assert validate(dblp_store(), changeset) == []
    assert validate(dblp_store(), changeset, write_shapes(tmp_path, "")) == []


def test_missing_shapes_file_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        check(dblp_store(), shapes=tmp_path / "missing.ttl")


def test_shapes_file_that_is_not_turtle_raises(tmp_path):
    with pytest.raises(SyntaxError):
        check(dblp_store(), shapes=write_shapes(tmp_path, "this is not turtle"))


def test_malformed_shape_raises_even_if_it_matches_nothing(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetClass ex:Unused ; sh:property [ sh:minCount 1 ] .",
    )
    with pytest.raises(ReportableRuntimeError):
        check(dblp_store(), shapes=shapes)


@pytest.mark.parametrize(
    ("rule", "value"),
    [
        ("sh:in ( 1.50 )", Literal("1.50", datatype=XSD.decimal)),
        ('sh:hasValue "x"^^<http://www.w3.org/2001/XMLSchema#string>', Literal("x")),
    ],
)
def test_literals_in_shapes_match_the_same_literals_in_triples(tmp_path, rule, value):
    shapes = write_shapes(
        tmp_path,
        f"ex:S a sh:NodeShape ; sh:targetClass ex:C ; sh:property [ sh:path ex:p ; {rule} ] .",
    )
    added = [Triple(EX.a, RDF.type, EX.C), Triple(EX.a, EX.p, value)]

    assert check(InMemoryGraphStore(), added, shapes=shapes) == []


def test_shapes_in_the_graph_are_not_used(tmp_path):
    malformed = [Triple(EX.S, RDF.type, SH.NodeShape), Triple(EX.S, SH.property, EX.no_path)]
    store = InMemoryGraphStore([*malformed, Triple(EX.S, SH.targetNode, EX.a)])

    assert check(store, [Triple(EX.a, EX.p, EX.b)], shapes=write_shapes(tmp_path, "")) == []


def test_check_that_pyshacl_cannot_run_raises(tmp_path):
    shapes = write_shapes(
        tmp_path,
        "ex:S a sh:NodeShape ; sh:targetNode ex:a ; sh:sparql [ sh:select"
        ' "SELECT $this WHERE { $this ?p ?o MINUS { $this ex:q ?o } }" ] .',
    )
    with pytest.raises(ValidationFailure):
        check(InMemoryGraphStore(), [Triple(EX.a, EX.p, EX.b)], shapes=shapes)
