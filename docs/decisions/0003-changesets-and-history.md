# 0003: Writes as changesets and the changeset history

**Status:** proposed · **Date:** 29.11.2026 · **Issue:** [#19](https://github.com/tpse2627-kgg/kgg-core/issues/19)

## Context

Every write to the graph must go through a changeset, so the history, and later the LDES stream, is complete. #17 defines `Changeset`, #18 gives `GraphStore.apply()`, which returns the effective changeset. Two questions were left open for this issue: whether empty changesets are recorded (0001) and where the history lives (0002). The REST API (tpse2627-kgg/kgg-django#5) and the database history (tpse2627-kgg/kgg-django#3) build on the answer.

## Decision

`kgg_core/changes.py` adds **`KnowledgeGraph`**, a `GraphStore` plus an ordered list of applied changesets.

| Method | Changeset it applies |
|---|---|
| `add(triples, author=, source=, id=)` | `added = triples` |
| `delete(triples, author=, source=, id=)` | `removed = triples` |
| `update(old, new, author=, source=, id=)` | `removed = {old}`, `added = {new}` |
| `apply(changeset)` | the given changeset, e.g. one rebuilt from an import |

All four return the **effective** changeset from `GraphStore.apply()`, and that is what goes into `history`.

- **Empty effective changesets are not recorded in `history`.** They change nothing, so they would only be noise in the history and in LDES. They are still returned, so the API can answer "nothing changed", and their id is remembered (see below).
- **Updating a missing triple raises `TripleNotFoundError`**, a `KeyError`, and changes nothing. Without that, `update` would silently turn into an add, and a `PATCH` on a triple that doesn't exist would succeed. The API maps it to 404. This also holds when the missing triple is "updated" to itself.
- **Updating a triple to itself** returns an empty changeset (the model forbids a triple in both `added` and `removed`).
- **A changeset id can be applied only once,** even if it changed nothing. `apply` raises `ChangesetExistsError`, a `ValueError`, before touching the store if the id was applied before. Otherwise a changeset that was a no-op once (adding a triple that was there) could change the graph when retried later (after the triple was deleted). The store of kgg-django rejects an id it already has, too.
- **A client can repeat a write safely** (tpse2627-kgg/kgg-django#41). It passes its own `id` to `add`, `delete` or `update`. If that id was applied before, nothing changes and `ChangesetExistsError` carries the stored changeset, also an empty one. It is an error and not a normal return value, so the caller can tell a repeat from a new write. `update` checks the id before the old triple, because the first write already removed it. The content is not compared: only the triples that really changed are stored.
- **`history` is a read-only tuple**, oldest first. Order is the order of `apply`, not the timestamps, which can tie.
- **The history lives in memory**, and `KnowledgeGraph(store, history=...)` continues a history loaded from storage. The store of kgg-django keeps every applied changeset on disk, empty ones included so their ids survive a restart, and kgg-django passes all stored ones back in on start. `KnowledgeGraph` keeps the empty ones out of `history` and raises `ValueError` if an id appears twice. We add no history interface until Track B needs more than that.
- **On disk the history is an LDES graph next to the current graph** ([kgg-django#26](https://github.com/tpse2627-kgg/kgg-django/issues/26)). Both are in the same pyoxigraph store: the current graph is the default graph, the history is the named graph `urn:kgg:history`, which only grows. The store writes a change and its member in one transaction. The format is in 0004. It replaces the SQLite table from tpse2627-kgg/kgg-django#3. Old data is not converted.

## Consequences

- kgg-django views only parse input, call `add`/`update`/`delete` and return the result. The rules live in the core.
- Writing to `store` directly bypasses the history. The docstring says so; nothing enforces it. Only a store with triples but no history at all is noticed: kgg-django does not load it.
- **The current graph and the stored history cannot differ.** If a write fails or the process is killed, either both have the change or none. The history in memory is extended only after the store has written the change.
- **Writes are locked within one process only** (tpse2627-kgg/kgg-django#23). `KnowledgeGraph` holds an `RLock` around every write: creating the changeset, the check for the old triple in `update`, and `apply`. The store numbers the changesets in the order it applies them, so both histories have the same order. Several threads are safe. Several worker processes do not work: pyoxigraph locks the store directory, so a second process cannot even open it. So run kgg-django with one process and several threads.
