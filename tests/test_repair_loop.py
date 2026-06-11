"""Stage F gate (the project's thesis): with a deliberately faulty
transformation, the verification runner catches the violation, localises it
to the injected change-type, the repair loop re-projects exactly the
implicated region, and the run ends green — with the whole loop logged.

Exercised for ALL FOUR demo change-types, faults injected in both language
backends simultaneously. A clean transform must verify green with no repairs
(control)."""
import shutil

import pytest

from specsync.codegen.java_gen import generate_java
from specsync.codegen.python_gen import generate_python
from specsync.differ import diff_devices
from specsync.runner import verify_and_repair
from specsync.svd_parser import parse_svd
from specsync.transform.transformer import transform

from conftest import SPECS

# fault kind -> property ids whose failure must be attributed to it
EXPECTED_VIOLATIONS = {
    "ChannelCountChanged": {"prop:channel.count:AUDIO.CH"},
    "FieldRenamed": {"prop:surface.field_exists:SENS.CFG.SCALE",
                     "prop:surface.field_absent:SENS.CFG.RANGE"},
    "AccessChanged": {"prop:access.write_rejected:SENS.CALIB"},
    "BitfieldResized": {"prop:field.roundtrip:CLK.CR.DIV",
                        "prop:field.position:CLK.CR.DIV"},
}

EXPECTED_REPAIR_REGION = {
    "ChannelCountChanged": "GROUP:AUDIO.CH",
    "FieldRenamed": "REG:SENS.CFG",
    "AccessChanged": "REG:SENS.CALIB",
    "BitfieldResized": "REG:CLK.CR",
}


@pytest.fixture(scope="module")
def models():
    v1 = parse_svd(SPECS / "device_v1.svd")
    v2 = parse_svd(SPECS / "device_v2.svd")
    return v1, v2, diff_devices(v1, v2)


def _fresh_transformed(models, root, inject_fault=None):
    v1, v2, changes = models
    generate_java(v1, root / "java")
    generate_python(v1, root / "python")
    transform("java", root / "java", v1, v2, changes,
              inject_fault=inject_fault)
    transform("python", root / "python", v1, v2, changes,
              inject_fault=inject_fault)
    return {"java": root / "java", "python": root / "python"}


def test_clean_transform_verifies_green_without_repairs(models, tmp_path):
    v1, v2, changes = models
    libs = _fresh_transformed(models, tmp_path)
    report = verify_and_repair(libs, v2, changes, tmp_path / "work")
    assert report.verdict == "consistent"
    assert len(report.iterations) == 1
    assert report.iterations[0].repairs == []
    for res in report.iterations[0].results.values():
        # 80 = 82 (v1 shape) - 3 (CALIB OFFSET setter props gone with RO)
        #    + 1 (RANGE absence property from the rename)
        assert res["green"] and res["total"] == 80


@pytest.mark.parametrize("fault", list(EXPECTED_VIOLATIONS))
def test_injected_fault_is_caught_localised_repaired(models, tmp_path, fault):
    v1, v2, changes = models
    libs = _fresh_transformed(models, tmp_path, inject_fault=fault)
    log_lines = []
    report = verify_and_repair(libs, v2, changes, tmp_path / "work",
                               log=log_lines.append)

    # 1. caught: first iteration is red in both languages
    first = report.iterations[0]
    for lang in ("java", "python"):
        failed = set(first.results[lang]["failed_properties"])
        assert failed, f"{lang}: fault {fault} not caught"
        # 2. localised: the must-fail properties for this fault are among the
        # failures, and every repair is attributed to the injected change
        assert EXPECTED_VIOLATIONS[fault] <= failed, (lang, failed)
    repair_kinds = {r["change_kind"] for r in first.repairs}
    assert repair_kinds == {fault}
    repair_regions = {r["region"] for r in first.repairs}
    assert repair_regions == {EXPECTED_REPAIR_REGION[fault]}
    assert {r["language"] for r in first.repairs} == {"java", "python"}

    # 3. repaired: loop converges to green within the cap
    assert report.verdict == "consistent"
    assert len(report.iterations) == 2
    last = report.iterations[-1]
    assert all(res["green"] for res in last.results.values())
    assert last.repairs == []

    # 4. logged: the loop's story is visible
    joined = "\n".join(log_lines)
    assert "property violation" in joined
    assert "repair [java]" in joined and "repair [python]" in joined


def test_compile_breaking_damage_takes_conservative_repair_path(models,
                                                                tmp_path):
    """If transformed code does not even compile (here: write() deleted while
    a setter still calls it), the runner cannot localise — it must fall back
    to re-projecting everything the changeset touched, and still end green."""
    from specsync.transform.regions import remove_region

    v1, v2, changes = models
    libs = _fresh_transformed(models, tmp_path)
    calib = (tmp_path / "java" / "src" / "com" / "aura" / "device"
             / "SensPeripheral.java")
    # CFG is RW in v2: deleting its WRITE region orphans the field setters
    calib.write_text(remove_region(calib.read_text(), "//", "WRITE",
                                   "SENS.CFG"))
    report = verify_and_repair(libs, v2, changes, tmp_path / "work")
    first = report.iterations[0]
    assert first.results["java"]["compile_error"] is not None
    assert first.results["python"]["green"]
    assert any(r["region"].startswith("FILE:") or r["region"].startswith("REG:")
               for r in first.repairs)
    assert {r["language"] for r in first.repairs} == {"java"}
    assert report.verdict == "consistent"
    assert len(report.iterations) == 2
