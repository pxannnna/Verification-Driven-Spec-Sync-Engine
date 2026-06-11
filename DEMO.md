# DEMO — exact commands for the live run

One-time setup (≈1 min):

```bash
pip install pytest hypothesis
(cd tools/javadeps && mvn dependency:copy-dependencies -DoutputDirectory=lib)
```

## Act 1 — the clean sync (≈25 s)

```bash
python -m specsync sync specs/device_v1.svd specs/device_v2.svd /tmp/demo
```

Talking points while it runs:
- the diff is **typed** (`ChannelCountChanged`, `FieldRenamed`,
  `AccessChanged`, `BitfieldResized`), not a text diff;
- the transforms are **edits inside marked regions** of existing code — show
  `/tmp/demo/java/src/com/aura/device/ClkPeripheral.java` afterwards: one
  constant changed, everything else untouched;
- 80 properties are derived from the *new spec* and run as generated
  jqwik/hypothesis suites in both languages;
- final verdict line says exactly what was checked — "property-tested, not
  formally proven".

## Act 2 — the wow moment: break the transformer, watch it heal (≈35 s)

```bash
python -m specsync sync specs/device_v1.svd specs/device_v2.svd /tmp/demo2 \
    --inject-fault BitfieldResized
```

What the audience sees in the log:
1. `FAULT INJECTED: change skipped` — the transformer deliberately ignores
   the DIV bitfield resize;
2. iteration 1: both languages fail exactly the DIV properties
   (`field.roundtrip`, `field.position` at `CLK.CR.DIV`);
3. the repair loop attributes the violations to `BitfieldResized at
   CLK.CR.DIV` and re-projects region `REG:CLK.CR` from the spec;
4. iteration 2: 80/80 green, equivalence checks pass, verdict consistent.

Other injectable faults if asked: `ChannelCountChanged`, `FieldRenamed`,
`AccessChanged` — all four are covered by the test suite
(`tests/test_repair_loop.py`).

## Act 3 — the dashboard replay

```bash
python -m specsync dashboard /tmp/demo2/specsync-report.json
# open /tmp/demo2/specsync-report.html in a browser (self-contained file)
```

Auto-plays: changeset → transformations (fault highlighted in amber) →
80-cell property grid going red on the violated properties → repair log
firing → grid turning fully green → equivalence ticks → final
"✓ CONSISTENT WITH SPEC (property-tested)".

## If asked "does the verification actually do anything?"

```bash
python -m pytest tests/test_repair_loop.py -q     # the thesis, all 4 faults
python -m pytest tests/ -q                        # all 43 gate tests, ~2 min
```

The negative control in `tests/test_oracle.py` also shows a hand-corrupted
library failing exactly the implicated properties and nothing else.
