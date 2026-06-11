"""Stage D gate: the oracle derives exactly the checked-in property catalogue
for v1; the generated jqwik and hypothesis suites pass against the v1
libraries; and (negative control) a deliberately broken library makes the
generated tests fail on exactly the implicated properties."""
import json
import subprocess
import sys
from pathlib import Path

import pytest

from specsync.buildtools import compile_java, java_deps_classpath, run_junit
from specsync.codegen.java_gen import generate_java
from specsync.codegen.python_gen import generate_python
from specsync.oracle import Property, derive_properties, localise
from specsync.differ import diff_devices
from specsync.svd_parser import parse_svd
from specsync.testgen.java_testgen import generate_java_tests
from specsync.testgen.python_testgen import generate_python_tests

from conftest import ROOT, SPECS


@pytest.fixture(scope="module")
def v1():
    return parse_svd(SPECS / "device_v1.svd")


@pytest.fixture(scope="module")
def v2():
    return parse_svd(SPECS / "device_v2.svd")


@pytest.fixture(scope="module")
def props(v1):
    return derive_properties(v1)


def test_catalogue_matches_checked_in_expectation(props):
    expected = json.loads(
        (ROOT / "tests" / "expectations" / "v1_properties.json").read_text())
    derived = [p.to_dict() for p in props]
    assert len(derived) == len(expected) == 82
    assert derived == expected


def test_v2_catalogue_adds_absence_and_rejection_properties(v1, v2):
    changes = diff_devices(v1, v2)
    props2 = derive_properties(v2, changes)
    by_id = {p.id: p for p in props2}
    # rename: old field name must be gone, new name properties present
    assert "prop:surface.field_absent:SENS.CFG.RANGE" in by_id
    assert "prop:surface.field_exists:SENS.CFG.SCALE" in by_id
    # access change: CALIB write must be rejected, setter absent
    assert "prop:access.write_rejected:SENS.CALIB" in by_id
    calib_field = by_id["prop:surface.field_exists:SENS.CALIB.OFFSET"]
    assert calib_field.params["has_setter"] is False
    assert calib_field.params["has_getter"] is True
    # channel cut: removed indices 2,3 explicitly rejected
    count = by_id["prop:channel.count:AUDIO.CH"]
    assert count.params["count"] == 2
    assert count.params["rejected_indices"] == [-1, 2, 3]
    # resize: new bound is 6 bits
    wb = by_id["prop:field.width_bound:CLK.CR.DIV"]
    assert wb.params["bit_width"] == 6 and wb.params["max_value"] == 63


def test_localise_failed_property_to_owning_change(v1, v2):
    changes = diff_devices(v1, v2)
    props2 = {p.id: p for p in derive_properties(v2, changes)}

    def owner(pid):
        c = localise(props2[pid], changes)
        return c.kind if c else None

    assert owner("prop:channel.count:AUDIO.CH") == "ChannelCountChanged"
    assert owner("prop:field.roundtrip:AUDIO.CH.CTRL.GAIN") == "ChannelCountChanged"
    assert owner("prop:surface.field_absent:SENS.CFG.RANGE") == "FieldRenamed"
    assert owner("prop:surface.field_exists:SENS.CFG.SCALE") == "FieldRenamed"
    assert owner("prop:access.write_rejected:SENS.CALIB") == "AccessChanged"
    assert owner("prop:surface.field_exists:SENS.CALIB.OFFSET") == "AccessChanged"
    assert owner("prop:field.width_bound:CLK.CR.DIV") == "BitfieldResized"
    # untouched paths attribute to no change
    assert owner("prop:reset.value:SYSCTL.ID") is None


def test_generated_java_suite_passes_on_v1(v1, props, tmp_path):
    generate_java(v1, tmp_path / "java")
    generate_java_tests(v1, props, tmp_path / "javatests")
    classes = tmp_path / "classes"
    r = compile_java([tmp_path / "java" / "src", tmp_path / "javatests"],
                     classes, classpath=java_deps_classpath())
    assert r.returncode == 0, r.stderr
    run = run_junit([classes])
    assert "82 tests successful" in run.stdout, run.stdout[-2000:]
    assert run.returncode == 0


def _run_pytest(test_dir: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, "-m", "pytest", str(test_dir), "-q", "-p", "no:cacheprovider"],
        capture_output=True, text=True, cwd=str(test_dir))


def test_generated_python_suite_passes_on_v1(v1, props, tmp_path):
    generate_python(v1, tmp_path / "python")
    generate_python_tests(v1, props, tmp_path / "pytests", tmp_path / "python")
    r = _run_pytest(tmp_path / "pytests")
    assert r.returncode == 0, r.stdout[-2000:]
    assert "82 passed" in r.stdout


def test_negative_control_broken_lib_fails_implicated_props_only(v1, props, tmp_path):
    """Corrupt CLK.CR.DIV's width in the Python lib (narrow 4 -> 3 bits):
    exactly the properties sensitive to a narrowed field must fail —
    roundtrip and position (values 8..15 now wrongly rejected). width_bound
    stays green for a *narrowing* fault (everything >= 16 is still rejected);
    it is the property that catches a widening fault instead."""
    generate_python(v1, tmp_path / "python")
    clk = tmp_path / "python" / "aura" / "clk.py"
    clk.write_text(clk.read_text().replace("DIV_BIT_WIDTH = 4",
                                           "DIV_BIT_WIDTH = 3"))
    generate_python_tests(v1, props, tmp_path / "pytests", tmp_path / "python")
    r = _run_pytest(tmp_path / "pytests")
    assert r.returncode != 0
    failed = {line.split("::")[1].split(" ")[0]
              for line in r.stdout.splitlines()
              if line.startswith("FAILED") or "::" in line and " FAILED" in line}
    failed = {n for n in failed if n.startswith("test_")}
    assert failed == {"test_field_roundtrip_CLK_CR_DIV",
                      "test_field_position_CLK_CR_DIV"}, failed
