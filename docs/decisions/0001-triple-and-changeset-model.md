# 0001: Data model for triples and changesets

**Status:** proposed · **Date:** 26.11.2026 · **Issue:** [#17](https://github.com/tpse2627-kgg/kgg-core/issues/17)

## Context

Everything in kgg-core builds on two types. The `GraphStore` (#18) stores triples, the changeset functions (#19) describe every write, and LDES versioning and the REST API in kgg-django build on both. Track B implements the same store with pyoxigraph (tpse2627-kgg/kgg-django#4), so the model must mean the same thing in both stores.

## Decision

Both types live in `kgg_core/model.py` and use rdflib terms.

**`Triple`** is a frozen, hashable dataclass with `subject`, `predicate` and `object`.

- The subject and the predicate are `URIRef`s. The object is a `URIRef` or a `Literal`.
- **Blank nodes are rejected.** They have no stable identity, so a client could not edit or delete them over the API, and pyoxigraph renames them. Data that contains blank nodes (OWL restrictions, RDF lists) is skolemised when it comes in: the RDF import in kgg-django replaces each blank node by the IRI `urn:kgg:bnode:<hash of the file>:<number>`, numbered in the order of the file (tpse2627-kgg/kgg-django#24). Importing the same file again then gives the same IRIs and adds nothing. rdflib's `Graph.skolemize()` cannot do this: rdflib gives blank nodes new names every time it reads a file.
- **Plain strings are rejected**, because `"Alice"` could mean an IRI or a literal.
- **IRIs and language tags are checked with pyoxigraph.** rdflib accepts invalid IRIs (no scheme, whitespace, `http://[bad`, a broken `%` escape) and invalid language tags (`en-a`) with at most a warning, but the pyoxigraph store rejects them. `Triple` and `check_pattern()` therefore build the pyoxigraph term and raise `ValueError` if that fails, so every store accepts exactly what pyoxigraph can hold. This makes pyoxigraph a dependency of kgg-core; kgg-django needs it anyway (#34).
- **`xsd:string` literals are stored as plain literals.** RDF 1.1 treats `"x"^^xsd:string` and `"x"` as the same value, rdflib does not, and pyoxigraph returns the typed form. Normalising keeps both stores consistent.
- **Typed literals are stored in pyoxigraph's canonical form.** pyoxigraph stores `"1.50"^^xsd:decimal` as `"1.5"`, `"1e1"^^xsd:float` as `"10"` and a `+00:00` offset as `Z`, and it lowercases language tags; rdflib keeps the written form. `Triple` takes the form pyoxigraph would store (it passes the literal through a small in-memory pyoxigraph store, cached), so both forms are one triple, a triple reads back as it was added, and the history shows what the store holds. Copies and pickles of a `Triple` go through the same checks again, because rdflib's own pickling would undo the canonical form (#35).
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
- **Literal normalisation.** rdflib normalises some typed literals by default, for example `"01"^^xsd:integer` becomes `"1"`. pyoxigraph keeps the original form. As long as all data passes through rdflib terms, both stores see the same value. The original form of such literals is lost, though. We accept that for now and leave rdflib's global setting alone.
- **No blank nodes, named graphs or quads yet.** Each can be added later without changing the existing fields.
