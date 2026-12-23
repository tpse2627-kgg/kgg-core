# 0001: Data model for triples and changesets

**Status:** proposed · **Date:** 26.11.2026 · **Issue:** [#17](https://github.com/tpse2627-kgg/kgg-core/issues/17)

## Context

Everything in kgg-core builds on two types. The `GraphStore` (#18) stores triples, the changeset functions (#19) describe every write, and LDES versioning and the REST API in kgg-django build on both. Track B implements the same store with Apache Jena Fuseki (tpse2627-kgg/kgg-django#33, before that with pyoxigraph), so the model must mean the same thing in both stores.

## Decision

Both types live in `kgg_core/model.py` and use rdflib terms.

**`Triple`** is a frozen, hashable dataclass with `subject`, `predicate` and `object`.

- The subject and the predicate are `URIRef`s. The object is a `URIRef` or a `Literal`.
- **Blank nodes are rejected.** They have no stable identity, so a client could not edit or delete them over the API, and Fuseki renames them. Data that contains blank nodes (OWL restrictions, RDF lists) is skolemised when it comes in: the RDF import in kgg-django replaces each blank node by the IRI `urn:kgg:bnode:<hash of the file>:<number>`, numbered in the order of the file (tpse2627-kgg/kgg-django#24). Importing the same file again then gives the same IRIs and adds nothing. rdflib's `Graph.skolemize()` cannot do this: rdflib gives blank nodes new names every time it reads a file.
- **Plain strings are rejected**, because `"Alice"` could mean an IRI or a literal.
- **IRIs and language tags are checked with our own patterns** in `model.py`. rdflib accepts invalid IRIs (no scheme, whitespace, `http://[bad`, a broken `%` escape) and invalid language tags (`en-a`) with at most a warning. Fuseki rejects some of them, keeps others and changes a few without an error. `Triple` and `check_pattern()` raise `ValueError` for all of them (#34).
- **`xsd:string` literals are stored as plain literals.** RDF 1.1 treats `"x"^^xsd:string` and `"x"` as the same value, rdflib does not. Normalising keeps both stores consistent.
- **Typed literals and language tags are stored in the form of Fuseki.** Its database, TDB2, keeps the value of numbers, booleans and dates, not the text: `"1.50"^^xsd:decimal` comes back as `"1.5"`, `"10"^^xsd:double` as `"10.0e0"`, `"1"^^xsd:boolean` as `"true"`, and `@en-us` as `@en-US`. The datatype stays, `"5"^^xsd:int` is not `"5"^^xsd:integer`. `Triple` changes the text in the same way (`kgg_core/literals.py`), so both forms are one triple, a triple reads back as it was added, and the history shows what Fuseki holds. This is more than cosmetic: a triple whose text Fuseki changes cannot be deleted afterwards. Copies and pickles of a `Triple` go through the same checks again, because rdflib's own pickling would undo the canonical form (#35).
- **A few valid terms are rejected**, because Fuseki 6.2.0 changes them into others without an error:
  - an `xsd:integer` of more than 64 bits (another number comes back), and an `xsd:long` of more than 56 bits (comes back as `xsd:integer`)
  - a date with the timezone `-00:15` or `-00:30` (the timezone is lost); no place uses these
  - an `xsd:dateTimeStamp` without a timezone (comes back as `xsd:dateTime`); it is not valid anyway
  - an IRI with `.` or `..` as a path segment or with `//` at the end of the path (the path is shortened)
- `as_tuple()` and `from_tuple()` convert to and from rdflib's `(s, p, o)` tuples.

**`Changeset`** is a frozen dataclass with these fields:

- `id`: a UUID, later the LDES member id (`urn:uuid:…`)
- `added`: `frozenset[Triple]`
- `removed`: `frozenset[Triple]`
- `author`: must not be empty
- `timestamp`: must be timezone-aware and is stored in UTC
- `source`: optional

`Changeset.create(...)` generates the id and the timestamp. The constructor is for rebuilding stored changesets. Both accept any iterable of triples.

- **An update is one changeset** that removes the old triple and adds the new one, so the history shows it as a single change.
- **A triple cannot be both added and removed.** Because of that, the order in which a store applies the two parts does not change the result.
- **An empty changeset is valid** (`is_empty`). Whether it is recorded in the history is decided in #19.

## Consequences

- One model is shared by every store and by the API layer. The type checks give clear errors instead of corrupt data.
- **Literal normalisation.** rdflib normalises some typed literals by default, for example `"01"^^xsd:integer` becomes `"1"`, and Fuseki does the same for more types (see above). The original form of such literals is lost. We accept that and leave rdflib's global setting alone.
- **The rules follow one version of Fuseki.** The contract tests (0002) compare many values with a real Fuseki. Run them before changing its version.
- **No blank nodes, named graphs or quads yet.** Each can be added later without changing the existing fields.
