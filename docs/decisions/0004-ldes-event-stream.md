# 0004: The changeset history as an LDES event stream

**Status:** proposed · **Date:** 12.12.2026 · **Issue:** [#41](https://github.com/tpse2627-kgg/kgg-core/issues/41)

## Context

Other systems should be able to follow every change to the graph, so the changeset history (0003) is published as a Linked Data Event Stream (LDES). The REST endpoint `GET /ldes` (tpse2627-kgg/kgg-django#14) serves it. The issue asks for one member per changeset with a timestamp path and a version-of relation, in pages that link to the next page.

Three facts from earlier decisions shape the design:

- A changeset is a diff: it holds only the triples that were added or removed, not the full state of anything. We agreed to publish these diffs as they are, because building a full version per member would mean replaying the history for every member.
- The history order is the order of `apply`. Timestamps can tie or even run backwards (two writers at once, a clock set back, imports with old timestamps), see 0003.
- The changeset `id` is the LDES member id (`urn:uuid:…`), see 0001.

The graph is meant to hold large amounts of data, so the stream must stay cheap to serve when the history grows.

## Decision

`kgg_core/ldes.py` adds **`ldes_page(history, page, *, stream_iri, graph_iri, page_size=100)`**, which returns one page of the stream as an `rdflib.Graph`: the stream head, the members of the page and the link to the next page. `KnowledgeGraph.ldes_page(page, ...)` does the same for its own history and slices the page directly from it, without copying the whole history. kgg-django serialises the graph and handles HTTP.

**Members.** Every changeset in the history is one member, described with the [Talis changeset vocabulary](http://purl.org/vocab/changeset/schema#) (`cs:`):

| Triple in the member | Value |
|---|---|
| `<urn:uuid:id> a cs:ChangeSet` | member IRI from the changeset id |
| `cs:subjectOfChange` | `graph_iri`, the graph the changeset belongs to |
| `schema:position` | position in the history, from 1, `xsd:integer` |
| `cs:createdDate` | `timestamp`, `xsd:dateTime` |
| `cs:creatorName` | `author` |
| `cs:addition` / `cs:removal` | one `rdf:Statement` per added or removed triple |

- **The statements are blank nodes, new ones for every member.** The reference client only takes blank nodes (or a named graph) into a member, so with IRIs the triples would be missing. A client reads each blank node only once, so a triple that one member adds and a later one removes needs its own node in each member.
- **The order is the position in the history, not the timestamp.** The head names only `ldes:sequencePath schema:position`. There is **no `ldes:timestampPath`**: a client would sort by time, which is wrong when timestamps run backwards. The timestamp is still in every member, so only the head has to change if this is revisited.
- **There is no `ldes:versionOfPath`.** A member is a diff, not a full version of an object. Clients that keep only the latest version of each object would drop every changeset but the last one. The link to the graph is `cs:subjectOfChange` in each member instead. Talis meant it for one resource per changeset, we use it for the whole graph.
- **`source` is not published.** The issue does not ask for it and it could expose file paths. It is only stored (see below) and can be published later as `dcterms:source`.

**Pages.** Page *n* is `<stream_iri>?page=n` and holds the positions `(n - 1) * page_size + 1` to `n * page_size`.

- Every page carries the full head, with `tree:view` pointing to the page itself.
- **A full page links to page *n + 1* at once**, with a `tree:GreaterThanOrEqualToRelation` on `schema:position` and the value `n * page_size + 1`, even while page *n + 1* is still empty. A full page therefore never changes again and carries `ldes:immutable true`, which clients check before the `Cache-Control` header. Whether a page is full is decided from the members actually read for it, so a write while the page is built cannot mark a short page as full. The last page has 0 to `page_size - 1` members, and an empty history gives an empty page 1.
- `page_size` is 100 by default. It must not change once clients read the stream, because that moves the page boundaries. The value should be checked with real data from the client.

**Errors.** A page past the last one raises `PageNotFoundError`, a `KeyError` (404 in the API). A `page` or `page_size` below 1 raises `ValueError` (400). `stream_iri` and `graph_iri` are checked like the IRIs of a triple (`TypeError`, `ValueError`), and `stream_iri` must not contain `?` or `#`, because the page IRIs are built from it.

**Reading the stream back** ([#50](https://github.com/tpse2627-kgg/kgg-core/issues/50)). `kgg_core/ldes_reader.py` rebuilds the graph from the pages alone, without our history. `graph_from_ldes(fetch, page)` returns the graph as a `GraphStore`. `LdesReader(fetch, page)` keeps it up to date: `update()` applies what is new and returns it as changesets. `python -m kgg_core.ldes_client <address>` uses it to follow a running server.

- **The caller passes `fetch`,** a function that gets the address of a page and returns it as N-Triples. So the core needs no HTTP library, and `GET /ldes` has to offer N-Triples.
- **Members are applied in the order of `schema:position`,** first the removals, then the additions. Reading continues at the page with the last applied member, because older pages never change.
- **Errors instead of a wrong graph.** `update()` raises `ValueError` before anything is applied if a position is missing or repeated, a member is incomplete, a page has no stream head (e.g. an empty answer), or a changeset does not fit the graph, such as removing a triple that is not there. The history holds only effective changesets (0003), so the last case is always an error.
- **A replaced history is an error too,** e.g. after the data on the server was deleted. The reader compares the id of the last applied changeset with the one now at that position. Start again with a new `LdesReader` then. Not detected for certain: a history that is replaced while one `update()` is still loading its pages, if the changesets of both happen to fit together.

**Storing the history** ([kgg-django#26](https://github.com/tpse2627-kgg/kgg-django/issues/26)). kgg-django keeps the history in the same format, as a named graph in the pyoxigraph store (0003). `member_triples()` in `kgg_core/ldes.py` describes one changeset for both, the published page and the store, and `read_history()` in `kgg_core/ldes_reader.py` reads the stored graph back. It differs from the published stream in four points:

- **Fixed internal IRIs:** `urn:kgg:history` for the stream, which is also the name of the graph, and `urn:kgg:graph` for the current graph. The public address is only known from the request, so `ldes_page()` still gets it from the caller.
- **No pages.** The stored stream has only its type, `ldes:sequencePath` and `tree:member`. The pages are built from the history in memory.
- **`source` is stored** as `dcterms:source`.
- **Empty changesets are stored** with id, author, time and source, so the id stays used. They have no `tree:member` and no `schema:position`, so they are not part of the stream.

`read_history()` raises `ValueError` if a position is missing or repeated, because `ldes_page()` would otherwise give other positions than before, and if a statement belongs to no member, because that change would be missing.

## Consequences

- **The stream differs from the wording of the issue:** no timestamp path and no version-of relation, for the reasons above. If the client needs to query the stream by time, `KnowledgeGraph.apply()` could reject timestamps older than the last one, and the head could then name `ldes:timestampPath` with `ldes:sequencePath` as the tie-breaker. That changes 0003 and needs its own issue.
- Clients cannot use their version features (e.g. building the state at a version), because members are diffs. A consumer applies `cs:addition` and `cs:removal` itself, as `LdesReader` does.
- **Members can be large.** Every changed triple becomes five triples in the member, and `page_size` counts members, not triples. A large import is one changeset and therefore one large member.
- kgg-django#14 builds `stream_iri` from the request URL, because clients check that a page IRI matches the URL they fetched. For the same reason `GET /ldes` without `page` redirects to `?page=1`. It can send full pages with `Cache-Control: immutable`, but not the last page.
- kgg-django#14 should send N-Triples only, because it keeps `xsd:double` values as they are. Turtle and JSON-LD do not: rdflib shortens doubles in Turtle (`49.87282534` becomes `4.987283e+01`) and writes them as JSON numbers in JSON-LD, so a client reads back another text (`10` becomes `1.0E1`). With `INF` or `NaN` the JSON is invalid and the whole page cannot be read.
- Validity is checked by hand with the reference client [`ldes-client`](https://github.com/rdf-connect/ldes-client), not in CI. The unit tests check the structure of the pages.
- The whole history still lives in memory (see 0003), so `ldes_page` reads it from there.
