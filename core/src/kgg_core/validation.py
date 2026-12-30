"""Check a changeset against SHACL shapes before it is applied.

:func:`validate` answers which rules a changeset would break. It changes
nothing and does not decide what happens with the changeset: rejecting it or
marking it for review is up to the caller.

See ``docs/decisions/0005-shacl-validation.md`` for the reasoning.
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from pathlib import Path

import pyshacl
from pyshacl.errors import ValidationFailure
from rdflib import SH, Graph, Literal, URIRef

from kgg_core.model import Changeset, Object, Triple, _check_object
from kgg_core.store import GraphStore

__all__ = ["Violation", "validate"]


@dataclass(frozen=True)
class Violation:
    """One rule that a changeset would break.

    Attributes:
        subject: The node that breaks the rule.
        predicate: The property the rule is about, or ``None`` if the rule is
            about the node itself or about a path of several properties.
        value: The value that breaks the rule, or ``None`` if no single value
            does, e.g. when a value is missing or there are too many.
        rule: The kind of rule as SHACL names it, e.g.
            ``sh:MaxCountConstraintComponent``.
        message: The explanation, from the shape if it has a ``sh:message``.
        new: The contradicting triples that the changeset adds.
        existing: The contradicting triples that are already in the graph.

    Triples contradict each other if they have the same subject and predicate
    but different objects, and the shape allows only one (``sh:maxCount 1``).
    For any other violation ``new`` and ``existing`` are empty, also if the
    limit is in a nested shape (``sh:node``, ``sh:and``), because SHACL then
    reports the outer rule.
    """

    subject: Object
    predicate: URIRef | None
    value: Object | None
    rule: URIRef
    message: str
    new: tuple[Triple, ...] = ()
    existing: tuple[Triple, ...] = ()


def validate(
    store: GraphStore, changeset: Changeset, shapes: Path | None = None
) -> list[Violation]:
    """Return the violations that applying *changeset* to *store* would cause.

    *shapes* is a Turtle file with SHACL shapes. Without it, or if it contains
    no shapes, everything is valid. Violations that are already in the graph
    are left out. The store is only read.

    If a subject already breaks a rule, breaking the same rule again with the
    same predicate and value is not reported, e.g. when ``sh:minCount 2`` goes
    from one value to none. Only ``sh:maxCount`` on one predicate is: it is
    reported whenever the changeset adds one of the values.

    Checking and applying are two steps. Do both under the same lock, or
    another write can change the graph in between.

    Raises:
        OSError: if the shapes file cannot be read.
        SyntaxError: if it is not valid Turtle.
        pyshacl.errors.ReportableRuntimeError: if a shape is malformed, or as
            its subclass ``ValidationFailure`` if pySHACL cannot run a check.
        re.error: if a ``sh:pattern`` is not a valid regular expression.
    """
    if shapes is None:
        return []
    # Parse once: blank nodes identify the shapes when both states are compared.
    shapes_graph = Graph().parse(data=shapes.read_bytes(), format="turtle")
    # pySHACL would take the shapes from the data instead.
    if not shapes_graph:
        return []
    # Give literals the form they have in a Triple, or 1.50 in a shape never matches.
    for s, p, o in list(shapes_graph):
        if isinstance(o, Literal):
            shapes_graph.remove((s, p, o))
            shapes_graph.add((s, p, _check_object(o)))
    before = set(store.triples())
    # shortcut: checks the whole graph, because a change can break a rule for another
    # subject. Limit it to the affected subjects when this gets too slow.
    found = _violations((before - changeset.removed) | changeset.added, shapes_graph, before)
    if not found:
        return []
    older = _violations(before, shapes_graph, before).keys()
    extended = {(t.subject, t.predicate) for t in changeset.added - before}
    # A set, because two shapes can give the same violation.
    caused = {
        violation
        for key, violation in found.items()
        if key not in older
        # "Too many values" looks the same with two and with three of them, so
        # it counts as new when the changeset adds one of the values.
        or (
            violation.rule == SH.MaxCountConstraintComponent
            and (violation.subject, violation.predicate) in extended
        )
    }
    return sorted(caused, key=str)


def _violations(
    triples: Iterable[Triple], shapes: Graph, before: set[Triple]
) -> dict[tuple, Violation]:
    """Return all violations in *triples*, by what identifies them in another state.

    Contradicting triples count as existing if they are in *before*.
    """
    graph = Graph()
    for triple in triples:
        graph.add(triple.as_tuple())
    # meta_shacl checks the shapes too, or a malformed one that matches nothing is ignored.
    _, report, _ = pyshacl.validate(graph, shacl_graph=shapes, meta_shacl=True)
    # pySHACL returns this error instead of raising it.
    if isinstance(report, ValidationFailure):
        raise report
    result = {}
    for node in report.objects(None, SH.result):
        shape = report.value(node, SH.sourceShape)
        subject = report.value(node, SH.focusNode)
        path = report.value(node, SH.resultPath)
        rule = report.value(node, SH.sourceConstraintComponent)
        values = []
        if (
            rule == SH.MaxCountConstraintComponent
            and isinstance(path, URIRef)
            and (shape, SH.maxCount, Literal(1)) in shapes
        ):
            values = sorted((Triple(subject, path, o) for o in graph[subject:path]), key=str)
        v = Violation(
            subject=subject,
            predicate=path if isinstance(path, URIRef) else None,
            value=report.value(node, SH.value),
            rule=rule,
            message=" / ".join(sorted(report.objects(node, SH.resultMessage))),
            new=tuple(t for t in values if t not in before),
            existing=tuple(t for t in values if t in before),
        )
        # The message and the triples are left out, because they can differ between the two states.
        key = (shape, v.subject, v.predicate, v.value, v.rule)
        result[key] = v
    return result
