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

- **Empty effective changesets are not recorded.** They change nothing, so they would only be noise in the history and in LDES. They are still returned, so the API can answer "nothing changed".
- **Updating a missing triple raises `KeyError`** and changes nothing. Without that, `update` would silently turn into an add, and a `PATCH` on a triple that doesn't exist would succeed. The API maps it to 404.
- **Updating a triple to itself** returns an empty changeset (the model forbids a triple in both `added` and `removed`).
- **A changeset id can be applied only once.** `apply` raises `ValueError` before touching the store if the id is already in the history, so a retried changeset can't change the graph and then fail to be stored (kgg-django rejects duplicate ids too).
- **`history` is a read-only tuple**, oldest first. Order is the order of `apply`, not the timestamps, which can tie.
- **The history lives in memory**, and `KnowledgeGraph(store, history=...)` continues a history loaded from storage. kgg-django saves each returned changeset that is not empty in the database (#3) and passes the stored ones back in on start. We add no history interface until Track B needs more than that.

## Consequences

- kgg-django views only parse input, call `add`/`update`/`delete` and return the result. The rules live in the core.
- Writing to `store` directly bypasses the history. The docstring says so; nothing enforces it.
- **The store write and the history entry are not atomic.** If the process dies in between, the graph and its history disagree. Fixing it needs a transaction across the pyoxigraph store and the database. It is marked as a `shortcut:` in the code.
- **No concurrency control.** Two Django workers writing at once can interleave. Same fix as above.
