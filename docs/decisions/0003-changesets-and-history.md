# 0003: Writes as changesets and the changeset history

**Status:** proposed · **Date:** 29.11.2026 · **Issue:** [#19](https://github.com/tpse2627-kgg/kgg-core/issues/19)

## Context

Every write to the graph must go through a changeset, so the history, and later the LDES stream, is complete. #17 defines `Changeset`, #18 gives `GraphStore.apply()`, which returns the effective changeset. Two questions were left open for this issue: whether empty changesets are recorded (0001) and where the history lives (0002). The REST API (tpse2627-kgg/kgg-django#5) and the database history (tpse2627-kgg/kgg-django#3) build on the answer.

## Decision

`kgg_core/changes.py` adds **`KnowledgeGraph`**, a `GraphStore` plus an ordered list of applied changesets.

| Method | Changeset it applies |
|---|---|
| `add(triples, author=, source=)` | `added = triples` |
| `delete(triples, author=, source=)` | `removed = triples` |
| `update(old, new, author=, source=)` | `removed = {old}`, `added = {new}` |
| `apply(changeset)` | the given changeset, e.g. one rebuilt from an import |

All four return the **effective** changeset from `GraphStore.apply()`, and that is what goes into `history`.

- **Empty effective changesets are not recorded in `history`.** They change nothing, so they would only be noise in the history and in LDES. They are still returned, so the API can answer "nothing changed", and their id is remembered (see below).
- **Updating a missing triple raises `TripleNotFoundError`**, a `KeyError`, and changes nothing. Without that, `update` would silently turn into an add, and a `PATCH` on a triple that doesn't exist would succeed. The API maps it to 404. This also holds when the missing triple is "updated" to itself.
- **Updating a triple to itself** returns an empty changeset (the model forbids a triple in both `added` and `removed`).
- **A changeset id can be applied only once,** even if it changed nothing. `apply` raises `ValueError` before touching the store if the id was applied before. Otherwise a changeset that was a no-op once (adding a triple that was there) could change the graph when retried later (after the triple was deleted). kgg-django rejects duplicate ids too.
- **`history` is a read-only tuple**, oldest first. Order is the order of `apply`, not the timestamps, which can tie.
- **The history lives in memory**, and `KnowledgeGraph(store, history=...)` continues a history loaded from storage. kgg-django saves every returned changeset in the database (#3), empty ones included so their ids survive a restart, and passes all stored ones back in on start. `KnowledgeGraph` keeps the empty ones out of `history` and raises `ValueError` if an id appears twice. We add no history interface until Track B needs more than that.

## Consequences

- kgg-django views only parse input, call `add`/`update`/`delete` and return the result. The rules live in the core.
- Writing to `store` directly bypasses the history. The docstring says so; nothing enforces it.
- **The store write and the history entry are not atomic.** If the process dies in between, the graph and its history disagree. Fixing it needs a transaction across the pyoxigraph store and the database. It is marked as a `shortcut:` in the code.
- **Writes are locked within one process only** (tpse2627-kgg/kgg-django#23). `KnowledgeGraph` holds an `RLock` around every write: creating the changeset, the check for the old triple in `update`, and `apply`. kgg-django adds its own lock around applying a changeset and saving it, so both histories have the same order. Several threads are safe. Several worker processes do not work: pyoxigraph locks the store directory, so a second process cannot even open it. So run kgg-django with one process and several threads.
