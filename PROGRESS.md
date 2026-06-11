# PROGRESS

Running log of stage gates. Updated after every gate.

| Stage | Status | Gate evidence |
|---|---|---|
| Plan | ✅ done | PLAN.md written, checked against goal |
| A — Parser | ✅ done | `tests/test_parser.py` (7 tests): full expectation of every register/field/access/reset/offset in v1+v2, four-change delta isolation, dict round-trip. All green. |
| B — Differ | ⬜ not started | |
| C — Generators | ⬜ not started | |
| D — Oracle + property tests | ⬜ not started | |
| E — Transformation | ⬜ not started | |
| F — Repair loop | ⬜ not started | |
| G — Cross-language equivalence | ⬜ not started | |
| H — CLI | ⬜ not started | |
| I — Dashboard (optional) | ⬜ not started | |

## Environment notes (for resumption)
- Python 3.11.15, pytest 9.0.3, hypothesis 6.155.2 installed via pip (system).
  If resuming in a fresh container: `pip3 install hypothesis pytest`.
- Java 21 (javac), Maven 3.9.11. jqwik 1.8.4 + junit-platform-console-standalone
  1.10.2 jars in `tools/javadeps/lib/` (fetched once via `cd tools/javadeps &&
  mvn dependency:copy-dependencies -DoutputDirectory=lib`). Jars are NOT committed;
  re-fetch on a fresh clone.
- Branch: `claude/laughing-newton-qxj2ri`.

## Next step
Stage A: author `specs/device_v1.svd` + `specs/device_v2.svd`, implement
`specsync/model.py` + `specsync/svd_parser.py`, write gate tests in `tests/`.
