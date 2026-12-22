# dblp sample

A small real sample for the validation tests ([#61](https://github.com/tpse2627-kgg/kgg-core/issues/61)).

| File | Content |
|---|---|
| `articles.ttl` | three journal articles from dblp, 72 triples |
| `shapes.ttl` | our own SHACL shapes: an article has one title and one year, and the year is an `xsd:gYear` |

**Source of `articles.ttl`:** the public SPARQL endpoint of dblp, <https://sparql.dblp.org/sparql>, read on 22.12.2026 with this query:

```sparql
CONSTRUCT { ?s ?p ?o } WHERE {
  VALUES ?s {
    <https://dblp.org/rec/journals/cacm/Codd70>
    <https://dblp.org/rec/journals/cacm/Knuth74>
    <https://dblp.org/rec/journals/cacm/Dijkstra68a>
  }
  ?s ?p ?o
  FILTER(!isBlank(?o))
}
```

The filter leaves out blank nodes (identifiers and author signatures), because `Triple` rejects them (decision 0001). Otherwise the data is unchanged, only written with prefixes.

**License:** dblp publishes its metadata under [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/), see the [announcement of the RDF data](https://blog.dblp.org/2022/03/02/dblp-in-rdf/) and the [license of the RDF dump](https://doi.org/10.4230/dblp.rdf.ntriples).

**Vocabulary:** `dblp:Article`, `dblp:title` and `dblp:yearOfPublication` are defined in the [dblp ontology](https://dblp.org/rdf/schema.ttl).

**Year pattern:** pySHACL 0.40 accepts `"abc"^^xsd:gYear`, although it is not a valid year. `shapes.ttl` therefore also checks the year with `sh:pattern "^[0-9]{4}$"`. That is stricter than `xsd:gYear`, which also allows a time zone, negative years and years with more than four digits.
