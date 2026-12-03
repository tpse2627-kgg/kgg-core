# Code review checklist

Applies to every pull request in all repositories. Reviewer assignment and timing are defined in [process.md](process.md#code-reviews).

The author verifies each point before requesting a review. The reviewer then checks the same points and leaves a comment for each one that is not met.

## Checklist

- [ ] **Scope:** The pull request references its issue (`Closes #<n>`) and contains only changes required by it.
- [ ] **Functionality:** The acceptance criteria are met and verified locally. Invalid input results in a clear error message.
- [ ] **Architecture:** Graph logic resides in kgg-core. Django views are limited to request handling and response formatting. The frontend only calls the REST API.
- [ ] **Tests:** New behaviour, including error cases, is covered by tests, and all tests pass.
- [ ] **Readability:** Names are descriptive; no debug output or commented-out code remains.
- [ ] **Documentation:** The README is updated where setup, usage or endpoints have changed.
- [ ] **Security:** No credentials, personal data or local files (`.venv`, `node_modules`, `db.sqlite3`) are committed.
- [ ] **Commits:** Messages follow the commit convention and state the reason for the change. AI assistance is credited as co-author.

## Feedback

- Comments address the code, not the author, and explain the reason for a requested change.
- Minor, optional suggestions are prefixed with `nit:`.
- The reviewer selects **Approve** when all points are met, or **Request changes** when changes are required before merging.
