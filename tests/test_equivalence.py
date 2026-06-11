"""Stage G gate: the transformed Java and Python v2 bindings agree on a
spec-derived battery of operations — identical outcome streams and identical
final bus memory images — and the battery genuinely exercises rejections."""
import pytest

from specsync.buildtools import compile_java
from specsync.codegen.java_gen import generate_java
from specsync.codegen.python_gen import generate_python
from specsync.differ import diff_devices
from specsync.equivalence import (generate_battery,
                                  generate_java_battery_runner,
                                  run_java_battery, run_python_battery)
from specsync.svd_parser import parse_svd
from specsync.testgen.java_testgen import R_JAVA
from specsync.transform.transformer import transform

from conftest import SPECS


@pytest.fixture(scope="module")
def setup(tmp_path_factory):
    root = tmp_path_factory.mktemp("stage_g")
    v1 = parse_svd(SPECS / "device_v1.svd")
    v2 = parse_svd(SPECS / "device_v2.svd")
    changes = diff_devices(v1, v2)
    generate_java(v1, root / "java")
    generate_python(v1, root / "python")
    transform("java", root / "java", v1, v2, changes)
    transform("python", root / "python", v1, v2, changes)
    return root, v2


def test_cross_language_battery_agrees(setup):
    root, v2 = setup
    ops = generate_battery(v2)
    # 13 register instances (2 channels x 2 regs + MASTER + 3 SENS + 2 CLK
    # + 3 SYSCTL) x 6 ops each, plus 3 invalid-channel-index probes
    assert len(ops) == 13 * 6 + 3

    harness = root / "battery"
    generate_java_battery_runner(v2, ops, harness)
    (harness / "R.java").write_text(R_JAVA)
    classes = root / "battery_classes"
    r = compile_java([root / "java" / "src", harness], classes)
    assert r.returncode == 0, r.stderr

    java_out = run_java_battery([classes])
    py_out = run_python_battery(root / "python", v2, ops)

    assert len(java_out["results"]) == len(py_out["results"]) == len(ops)
    mismatches = [
        (i, ops[i], j, p)
        for i, (j, p) in enumerate(zip(java_out["results"],
                                       py_out["results"])) if j != p]
    assert mismatches == []
    assert java_out["memory"] == py_out["memory"]
    assert len(java_out["memory"]) > 0


def test_battery_exercises_interesting_outcomes(setup):
    root, v2 = setup
    ops = generate_battery(v2)
    py_out = run_python_battery(root / "python", v2, ops)
    outcomes = {r.get("outcome") for r in py_out["results"]}
    # rejections of out-of-range field values, invalid channel indices, and
    # writes to the now-RO CALIB register must all actually occur
    assert "REJECTED_RANGE" in outcomes
    assert "REJECTED_INDEX" in outcomes
    assert "NO_METHOD" in outcomes
    assert "OK" in outcomes
    assert any("value" in r for r in py_out["results"])


def test_battery_is_deterministic(setup):
    _, v2 = setup
    assert generate_battery(v2) == generate_battery(v2)
    assert generate_battery(v2, seed=1) != generate_battery(v2, seed=2)
