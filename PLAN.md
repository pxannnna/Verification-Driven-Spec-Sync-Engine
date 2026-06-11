# PLAN — Verification-Driven Spec Sync Engine

## Goal restated (sanity check against the spec)

A CMSIS-SVD register map is the single source of truth. Two projections of it exist:
a generated **Java control library** and an equivalent **Python binding**. When the
spec changes (v1 → v2), the engine **transforms** both artifacts and then **verifies**
the result against an oracle derived from the new spec: property-based tests
(jqwik for Java, hypothesis for Python), a semantic-equivalence check of transformed
vs. regenerated code, a cross-language equivalence battery, and a repair loop that
turns test failures into targeted re-transformations until the run is green.

**Scope guard:** no formal proof, no theorem proving. "Verified" throughout this
project means: *spec-derived oracle + property-based tests + equivalence checks +
repair loop*. All artifacts must use that language ("property-tested", "checked",
"consistent with spec under the generated test battery") — never "formally verified".

The verification layer (stages D–G) is the product; code generation is a component.

## Toolchain decisions (confirmed available in this environment)

- **Engine language:** Python 3.11 (parser, differ, generators, transformers, oracle,
  test generators, runner, CLI). Engine's own unit tests: pytest.
- **Java artifact:** plain Java 21, compiled with `javac`, property tests with
  **jqwik 1.8.4** run via `junit-platform-console-standalone` (jars already fetched
  into `tools/javadeps/lib/` via Maven — no per-cycle Maven overhead).
- **Python artifact:** plain Python package, property tests with **hypothesis** + pytest.

## Repository layout

```
specs/device_v1.svd, device_v2.svd      # synthetic CMSIS-SVD inputs
specsync/                               # the engine (Python package)
  model.py        canonical model
  svd_parser.py   SVD → canonical model
  differ.py       canonical × canonical → typed changeset
  changes.py      changeset type definitions
  codegen/        java_gen.py, python_gen.py (clean generation from model)
  transform/      java_transform.py, python_transform.py (changeset-driven edits)
  oracle.py       canonical model → property catalogue
  testgen/        java_testgen.py, python_testgen.py (properties → runnable tests)
  runner.py       verification runner + repair loop
  equivalence.py  transformed≡regenerated check + cross-language battery
  cli.py          `sync <old.svd> <new.svd> <repo>`
  report.py       structured run report (JSON + text)
tests/                                  # engine unit tests (the gates)
tools/javadeps/lib/                     # jqwik + junit jars (committed pom, fetched jars)
workspace/                              # generated libraries live here during runs
dashboard/                              # stage I, optional
```

## Canonical model schema

Parsed from SVD, normalised (dim-expanded clusters become ChannelGroups; access
inherited peripheral→register→field; sizes defaulted). All addresses/offsets in ints.

```python
Access = Enum("RW", "RO", "WO")

@dataclass Field:
    name: str
    bit_offset: int
    bit_width: int
    access: Access          # effective access (inherits from register)
    description: str

@dataclass Register:
    name: str
    address_offset: int     # relative to peripheral base (or channel block base)
    size: int               # bits, default 32
    access: Access
    reset_value: int
    fields: list[Field]     # may be empty ⇒ whole-register value semantics

@dataclass ChannelGroup:    # normalised from SVD <cluster dim=N>
    name: str               # e.g. "CH"
    count: int
    address_offset: int     # offset of channel 0
    stride: int             # dimIncrement
    registers: list[Register]

@dataclass Peripheral:
    name: str
    base_address: int
    description: str
    registers: list[Register]
    channel_groups: list[ChannelGroup]

@dataclass Device:
    name: str
    version: str
    peripherals: list[Peripheral]
```

## Synthetic specs and the v1→v2 test matrix

`device_v1.svd` — fictional `AURA100` audio/sensor chip, 4 peripherals:
- **AUDIO** — channel cluster `CH` dim=4 (regs: `CTRL` RW with fields EN[0:0],
  GAIN[1:4], MUTE[5:5]; `LEVEL` RO), plus global `MASTER` RW.
- **SENS** — `CFG` RW (fields MODE[0:2] width 3, RANGE[3:4]), `DATA` RO, `CALIB` RW.
- **CLK** — `CR` RW (fields SRC[0:1], DIV[2:5]), `SR` RO.
- **SYSCTL** — `ID` RO, `RESET` WO, `STATUS` RO.

`device_v2.svd` — the `AURA200` variant, exactly four change-types:
1. **ChannelCountChanged**: AUDIO.CH dim 4 → 2.
2. **FieldRenamed**: SENS.CFG.RANGE → SCALE (same offset/width/access).
3. **AccessChanged**: SENS.CALIB RW → RO.
4. **BitfieldResized**: CLK.CR.DIV width 4 → 6 (widened; SRC unchanged).

## Changeset type definitions

Typed, structured records — each carries enough to drive both transformation and
oracle generation. Diff keys on names within matching parents; rename detection:
a removed+added field pair at identical (offset, width, access) within the same
register is folded into `FieldRenamed`.

```python
ChannelCountChanged(peripheral, group, old_count, new_count)
FieldRenamed(peripheral, register, old_name, new_name)
AccessChanged(peripheral, register, old_access, new_access)        # register-level
FieldAccessChanged(peripheral, register, field, old, new)          # field-level
BitfieldResized(peripheral, register, field, old_width, new_width, old_offset, new_offset)
RegisterAdded(peripheral, register_model) / RegisterRemoved(peripheral, register)
FieldAdded(peripheral, register, field_model) / FieldRemoved(peripheral, register, field)
PeripheralAdded(peripheral_model) / PeripheralRemoved(peripheral)
ResetValueChanged(peripheral, register, old, new)
```

## Generated library surface (identical in both languages)

The library is a typed control layer over an abstract bus:
- `Bus` interface: `read(addr) -> int`, `write(addr, value)`. A `SimBus` (simple
  memory map initialised to reset values) ships with the library for testing.
- `Device` root exposes one object per peripheral; peripherals expose one object
  per register and a fixed-length channel list (`device.audio.ch[i].ctrl`).
- Register objects: `read()` always; `write(v)` only if writable — **RO registers
  have no write method in Java and raise `ReadOnlyError` in Python's** (surface rule:
  Java omits the method, Python defines it to raise — the cross-language battery
  treats "absent" and "raises" as the same observable outcome: write rejected).
  *(Decision for symmetry: both languages raise on RO write and the method is
  generated only for RW/WO in Java — final call made in Stage C and recorded.)*
- Field accessors: `get_<field>()`, `set_<field>(v)`; setters validate
  `0 <= v < 2**width`, raising on violation; read-modify-write on the register.
- Generated files carry per-register/per-field region markers
  (`// region:REG:AUDIO.MASTER` … `// endregion`) so the transformer can do
  targeted edits and preserve everything outside affected regions.

## Property catalogue (oracle output)

For each device model the oracle derives a flat list of typed properties, each with
a stable id (`prop:<kind>:<path>`), the path into the model, and expected values.
Property kinds:

| kind | derived from | meaning (checked by generated tests) |
|---|---|---|
| `surface.register_exists` | every register | accessor object present at path |
| `surface.register_absent` | diff context | removed register has no accessor |
| `surface.field_exists` / `field_absent` | fields (and old names after rename) | getter/setter presence matches spec |
| `access.write_rejected` | RO registers | write raises / is impossible |
| `access.write_accepted` | RW registers | write(v) then read() == v (via SimBus, masked to size) |
| `access.read_value` | readable registers | read() returns bus value at the correct absolute address |
| `field.width_bound` | every writable field | set(v) accepted for all v in [0, 2^w); rejected for v in [2^w, 2^size) samples |
| `field.position` | every writable field | set on field changes only bits [offset, offset+width); neighbours untouched |
| `field.roundtrip` | every readable+writable field | set(v); get() == v for all v in range |
| `reset.value` | every register | fresh SimBus ⇒ read() == reset_value |
| `channel.count` | every channel group | exactly N channel objects; index N is out of range |
| `channel.addressing` | every channel group | channel i register ops hit base + offset + i*stride |

Counts are asserted against a checked-in expectation file for v1 (Stage D gate).
Property tests are *generated* from this catalogue — jqwik `@Property` methods and
hypothesis `@given` tests — never hand-written per case.

## Transformation strategy (Stage E)

Rule-based, changeset-driven edits on the existing generated sources, scoped to
region markers: rename identifiers within a field's regions, delete/neuter write
paths for AccessChanged, update width mask constants for BitfieldResized, update
the channel count constant and array construction for ChannelCountChanged.
Unaffected regions must be byte-identical after transformation (asserted).
**Equivalence gate:** transformed(v1 code, changeset) must equal regenerate(v2) on
the observable surface — checked by (a) extracting the public API of both via
reflection/introspection and comparing, and (b) running the full v2 property suite
against the transformed code. Byte-equality is *not* required (comments/ordering may
differ); surface + behaviour equality is.

## Repair loop (Stage F — the thesis)

```
transform → generate v2 property tests → run (Java + Python)
  → on failure: parse test id → property id → owning change (localisation)
  → repair: re-project the affected region(s) from the v2 canonical model
    (regenerate the minimal unit that owns the violated property) → re-run
  → cap at N=3 iterations; log every iteration to the run report
```

Repair is honest: localisation comes from the property↔change mapping the oracle
records; the fix regenerates only the implicated unit from the target model. Proven
by fault injection: `--inject-fault <change-type>` makes the transformer deliberately
mishandle one change-type; the gate asserts the runner catches it, attributes it to
the right property, repairs it, and ends green — with the loop visible in the log.

## Cross-language equivalence (Stage G)

A generated input battery (seeded PRNG over the v2 model: sequences of register
reads/writes and field get/sets, including out-of-range values) is executed by a
generated Java runner and a Python runner against their own SimBus. Each op yields
an observable outcome: value, `REJECTED`, or `ERROR`. Final memory state is dumped.
Gate: outcome streams and final memory images are identical.

## Stages and gates (execution order)

- **A — Parser + normaliser.** Gate: parse both SVDs; assert every register/field/
  access/reset/offset captured (expectation fixtures); pytest green. Includes a
  round-trip check (model → dict → model).
- **B — Differ.** Gate: diff(v1,v2) == exactly the 4 expected typed changes;
  diff(v1,v1) == empty. Asserted by tests.
- **C — Generators (clean).** Gate: generate Java + Python from v1; `javac` compiles;
  `import` works; smoke test does a register write/read in each.
- **D — Oracle + property tests.** Gate: property catalogue for v1 matches checked-in
  expectation (count + content); generated jqwik + hypothesis suites pass on v1 libs.
- **E — Transformation.** Gate: transformed v1→v2 ≡ regenerated v2 (surface +
  behaviour, incl. full v2 property suite); unaffected regions byte-identical.
- **F — Repair loop.** Gate: injected fault per the plan above → caught → localised →
  repaired → green, loop logged.
- **G — Cross-language equivalence.** Gate: battery outcomes + memory identical.
- **H — CLI.** Gate: `python -m specsync sync specs/device_v1.svd specs/device_v2.svd
  workspace/demo` runs A–G end-to-end, prints structured report, exit code reflects
  verdict.
- **I — Dashboard (optional, last).** Static local web UI replaying one run's JSON
  report: diff → transforms → test grid red→green → repair loop → final ✓.

After each gate: update `PROGRESS.md`, commit. Deliverables: repo, `README.md`
(precise definition of "verified"), `PLAN.md`, `PROGRESS.md`, `DEMO.md`.

## Risks / mitigations

- jqwik run wiring (console launcher) — jars already fetched; smoke-test in Stage C/D.
- Rename detection ambiguity — only fold removed+added into rename on exact
  (offset,width,access) match and same register; otherwise report add+remove.
- Java/Python surface symmetry — decided in Stage C, recorded in README; the
  equivalence battery normalises "write rejected" across languages.
- Keep generated code dependency-free (stdlib only) so compilation never needs network.
