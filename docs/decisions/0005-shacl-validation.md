# 0005: Validation against an ontology with SHACL

**Status:** proposed · **Date:** 22.12.2026 · **Issues:** [#61](https://github.com/tpse2627-kgg/kgg-core/issues/61), [#62](https://github.com/tpse2627-kgg/kgg-core/issues/62)

## Context

Triples that violate the ontology should be rejected or marked for review. For that we need to know, before a changeset is applied, which rules it would break. The AG has not given us an ontology yet. He suggested dblp data, so we start with a few rules for it.

## Decision

`kgg_core/validation.py` adds **`validate(store, changeset, shapes=None)`**. It returns a list of `Violation`s and changes nothing. The caller decides whether to reject the changeset or to mark it for review.

- **The rules are SHACL shapes in a Turtle file**, checked with [pySHACL](https://github.com/RDFLib/pySHACL) (Apache-2.0). SHACL is the W3C standard for checking RDF data, so the rules are data and not Python code, and the AG can change them without us.
- **Without shapes everything is valid.** This holds for no file and for a file that contains no shapes. A file that is missing or is not Turtle raises an error, and so does a shape that breaks the syntax rules of SHACL, e.g. a property shape without `sh:path`. **Misspelled terms are not noticed:** `sh:mincount` instead of `sh:minCount` is just an unknown property, and the rule is silently missing. So test new shapes with an example that must fail.
- **A `Violation`** has the subject, the predicate, the value, the rule (the SHACL constraint component, e.g. `sh:MaxCountConstraintComponent`) and the message. The predicate is `None` if the rule is about the node itself or a longer path. The value is `None` if no single value is wrong, e.g. when one is missing or there are too many. Results of every `sh:severity` are returned.
- **Only violations that the changeset causes are returned.** We check the graph as it would be afterwards. If that finds something, we check the current graph too and leave out what is already there. Two violations are the same if shape, subject, predicate, value and rule are the same. So a changeset that fixes one violation of an article and causes another one returns only the new one.
- **"Too many values" is returned again if the changeset adds one of the values.** SHACL reports two titles and three titles in the same way, so the comparison alone would hide a third title, or two titles that are replaced by two others. The other side of this: correcting one of two existing titles is reported as well, because the new title still conflicts with the other one. This works for `sh:maxCount` on a single predicate only.
- **Limit: a rule that is already broken is not reported again.** If a subject already breaks a rule, breaking the same rule further with the same predicate and value looks the same to us. Examples: `sh:minCount 2` when the number of values goes from one to none, or `sh:class ex:B, ex:C` when the value already lacks one class and loses the other.
- **The whole graph is checked, not only the subjects in the changeset.** A change can break a rule for another subject: if an author loses the type `dblp:Person`, an article that requires one becomes invalid.

### When two triples contradict each other

**Two triples contradict each other if they have the same subject and predicate but different objects, and the shapes allow only one value there (`sh:maxCount 1`).** Example: an article has the year 2025 and a new triple says 2026. This is our suggestion. The AG has not said yet when two triples contradict each other for him, so it holds until he says something else.

- **The violation of `sh:maxCount` also returns these triples**, so that a reviewer can see them side by side: `new` has those that the changeset adds, `existing` those that are already in the graph. It stays one violation, however many triples there are. There is no second check, we only look up the values for the result we already have.
- **`existing` is empty** if the contradicting triples are all in the same changeset. **`new` is empty** if the changeset only makes the rule apply, e.g. when it gives the type `dblp:Article` to something that already has two titles.
- **A value that the changeset removes is not part of it.** So replacing the old value, as `PATCH` does, is no contradiction.
- **Both are empty for every other violation**, also for `sh:maxCount 2` with three values: there are too many values, but no two of them contradict each other. The same holds for `sh:maxCount 1` on a path of several properties. **Limit:** they are also empty if `sh:maxCount 1` is in a nested shape (`sh:node`, `sh:and`), because SHACL then reports the outer rule. So put the limit directly on the shape that is checked.

### Example shapes for dblp

`core/tests/data/dblp/shapes.ttl`: a `dblp:Article` has one `dblp:title` and one `dblp:yearOfPublication`, and the year is an `xsd:gYear`. pySHACL 0.40 accepts `"abc"^^xsd:gYear`, so the shape also requires four digits (`sh:pattern`). This is stricter than `xsd:gYear`, which also allows a time zone, negative years and longer years. A wrong year can therefore break two rules at once.

### If the AG only has an OWL ontology

An OWL ontology is not enough for this check. OWL is made for inference, not for validation, and it assumes that data can be incomplete. If an article has no title, a reasoner concludes that the title is unknown, not that the article is wrong. If a property may have only one value and has two IRIs, it concludes that both mean the same thing. `rdfs:range` does not reject a wrong value either, it gives the value a type.

We would then write shapes next to the ontology, using its classes and properties. Ranges and cardinalities can be taken over as `sh:datatype`, `sh:class`, `sh:minCount` and `sh:maxCount`. The AG has to confirm which of them are meant as strict rules. The dblp ontology shows why this step is needed: it defines the range of `dblp:yearOfPublication`, but it does not say that an article has only one.

Passing the OWL file itself as `shapes` finds nothing, because it contains no shapes. The class hierarchy of the ontology is not used either: `sh:targetClass` matches a subclass only if the `rdfs:subClassOf` triple is in the graph. dblp gives every article both types, `dblp:Article` and `dblp:Publication`.

## Time for 100,000 triples

| Changeset | Median of 5 calls |
|---|---|
| adds one valid triple (one check) | 2.1 s |
| adds a second title (two checks: after and before) | 4.4 s |

Measured on 22.12.2026 with the code of #61: `validate()` was called directly and timed with `time.perf_counter()`, including reading the shapes file and building the graphs. The graph was generated: 20,000 articles with 5 triples each (type, title, year, author, pages) in an `InMemoryGraphStore`, with the example shapes from above. Computer: Intel Core i9-13900H, 32 GB RAM, Windows 11, Python 3.12.6, pySHACL 0.40.2, rdflib 7.6.0.

## Consequences

- **The time grows with the graph, not with the changeset**, because every call reads and checks all triples. That is fine for the sizes we have now. For much larger graphs or many small writes the check has to be limited to the affected subjects.
- **Checking and applying must happen under the same lock.** Otherwise another write can change the graph in between, and two changesets that are valid on their own can break a rule together. `KnowledgeGraph` has such a lock (0003), but it is private. Whoever connects the check to the writes has to do both steps inside it. Other writes wait during the check.
- kgg-core depends on pySHACL now, and kgg-django installs it too.
