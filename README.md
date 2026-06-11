# Verification-Driven Spec Sync Engine

A chip's register map (an [ARM CMSIS-SVD](https://open-cmsis-pack.github.io/svd-spec/main/index.html)
file) is the single source of truth. Two artifacts are *projections* of it: a
typed **Java control library** and an equivalent **Python binding**. When the
spec changes — a new chip variant with channels removed, a field renamed, a
register made read-only, a bitfield widened — this engine **transforms both
artifacts to match** and then **checks the result against the spec itself**,
repairing its own transformation until the output demonstrably satisfies an
oracle derived from the new spec.

The code generation is a component. **The verification layer is the product**:

```
old.svd ──parse──┐
                 ├──diff──> typed changeset ──transform──> edited Java + Python
new.svd ──parse──┤                                              │
                 └──derive──> property oracle ──generate──> jqwik + hypothesis suites
                                                                │
                              ┌─── run suites against edited code
                              │         │ violations?
                              │         ├── localise failure -> owning change
                              │         ├── re-project implicated region from spec
                              │         └── re-run (capped loop, fully logged)
                              │
                              ├─── transformed ≡ regenerated (observable surface)
                              └─── Java ≡ Python (randomised op battery)
                                        │
                                  verdict + JSON report (+ HTML replay)
```

## What "verified" means here — precisely

When the engine prints `CONSISTENT WITH SPEC`, it means **all** of:

1. **Property-tested against a spec-derived oracle.** Every property in a
   catalogue derived mechanically from the new SVD (≈80 for the demo device)
   holds under generated property-based tests — [jqwik](https://jqwik.net)
   for Java, [hypothesis](https://hypothesis.readthedocs.io) for Python.
   Expected addresses, widths, masks, reset values, counts and surface names
   are literals computed from the spec, never read back from the code under
   test. Property kinds: register/field surface presence *and absence*
   (renamed/removed names must be gone), access enforcement (read-only ⇒ no
   write path; width violations rejected), read/write/reset behaviour against
   the spec address map, field bit-positioning (neighbour bits untouched),
   channel count and per-channel addressing.
2. **Transformed ≡ regenerated.** The edited code equals a from-scratch
   generation from the new spec on its whole observable surface (reflective
   class-graph dump in Java, instance walk in Python) — while everything
   outside the regions owned by the changeset, including hand-added comments,
   is preserved byte-for-byte.
3. **Cross-language agreement.** Both bindings produce identical outcome
   streams and identical final memory images on a deterministic, spec-derived
   battery of reads, writes, in/out-of-range field sets and invalid channel
   indices.

**This is not formal verification.** No theorem prover, no proof. It is
property-based testing plus equivalence checking plus a repair loop, and the
output language everywhere reflects that.

## The repair loop (the thesis)

Failures are parsed back to property ids (suite manifests map test names to
properties), each violated property is localised to the changeset entry that
owns it by longest path-prefix match, and the repair re-projects exactly the
implicated marked region of the source file from the new canonical model —
a fix that is correct by construction for that region. The loop re-verifies
until green (capped, default 3 iterations) and logs every step.

This is demonstrated honestly: `--inject-fault <ChangeKind>` makes the
transformer deliberately mis-apply one change-type (skip the resize, leave a
stale setter behind, half-apply a rename). The test suite proves — for **all
four** demo change-types, in **both** languages — that verification catches
the fault, attributes it to the right change, repairs the right region, and
ends green. Transformed code that doesn't even compile takes a conservative
whole-file repair path and also converges.

## Quick start

Requirements: Python ≥ 3.11 with `pytest` + `hypothesis`; JDK ≥ 17; Maven
(once, to fetch test jars).

```bash
pip install pytest hypothesis
(cd tools/javadeps && mvn dependency:copy-dependencies -DoutputDirectory=lib)

# full pipeline on the demo specs (AURA v1 -> v2)
python -m specsync sync specs/device_v1.svd specs/device_v2.svd /tmp/demo

# watch the verification layer catch and repair a deliberately broken transform
python -m specsync sync specs/device_v1.svd specs/device_v2.svd /tmp/demo2 \
    --inject-fault BitfieldResized

# render the run as a self-contained HTML replay
python -m specsync dashboard /tmp/demo2/specsync-report.json
```

Exit code 0 ⇔ verdict `consistent`. The JSON report (changeset, edits,
per-iteration results, repairs, equivalence outcomes) lands in
`<repo>/specsync-report.json`.

## Demo specs and change matrix

`specs/device_v1.svd` is a small fictional audio/sensor device (4
peripherals; the AUDIO peripheral has a 4-channel register cluster).
`specs/device_v2.svd` is the next variant, differing by exactly the four
core change-types:

| change | where | typed change record |
|---|---|---|
| 4 channels → 2 | `AUDIO.CH` | `ChannelCountChanged` |
| field renamed `RANGE` → `SCALE` | `SENS.CFG` | `FieldRenamed` |
| register RW → RO | `SENS.CALIB` | `AccessChanged` |
| bitfield widened 4 → 6 bits | `CLK.CR.DIV` | `BitfieldResized` |

## Repository map

```
specs/                  demo SVD files (v1, v2)
specsync/
  svd_parser.py         SVD -> canonical model (inheritance resolved, dim'd
  model.py              clusters normalised to channel groups)
  differ.py, changes.py canonical x canonical -> typed changeset
  codegen/              clean generation: Java + Python libraries with
                        per-unit region markers
  transform/            changeset-driven *edits* of existing code (regions
                        outside the changeset preserved verbatim) +
                        re-projection primitives used by the repair loop
  oracle.py             model (+changeset) -> property catalogue
  testgen/              property catalogue -> jqwik / hypothesis suites
  runner.py             verification runner + repair loop
  equivalence.py        surface dumps + cross-language battery
  cli.py, dashboard.py  pipeline entry point, HTML replay
tests/                  the stage gates (43 tests; ~2 min — they compile and
                        run the generated suites repeatedly)
tools/javadeps/         pom for fetching the jqwik/JUnit jars
tools/java/             SurfaceDump.java (reflective surface extractor)
```

`PLAN.md` is the design (canonical model schema, changeset types, property
catalogue); `PROGRESS.md` is the per-stage gate evidence; `DEMO.md` is the
exact presentation script.

## Honest limitations

- Verification quality is bounded by the oracle: properties cover surface,
  access rules, value/addressing behaviour, widths and channel structure of
  the supported SVD subset — not timing, side effects, or hardware semantics
  beyond the register model.
- The repair primitive is re-projection from the spec. It always converges
  for projection bugs (anything expressible as "this region is wrong"), which
  is the failure class transformation can introduce; it cannot fix a wrong
  *spec* or a wrong *oracle* — by design, those are the trusted base.
- Targeted (structure-preserving) edits are implemented for the four demo
  change-types; other change kinds fall back to re-projecting the owning
  peripheral file, which is correct but less preservation-friendly.
- The simulated bus is plain word storage; access rules live in the typed
  surface (that is what the libraries promise, and what is tested).
