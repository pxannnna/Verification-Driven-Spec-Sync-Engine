"""Stage H gate: one command runs the whole pipeline (parse -> diff ->
transform -> verify/repair -> equivalence -> report) on the demo specs,
prints the structured report, and its exit code reflects the verdict."""
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT, SPECS

V1 = str(SPECS / "device_v1.svd")
V2 = str(SPECS / "device_v2.svd")


def _sync(repo, *extra):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    return subprocess.run(
        [sys.executable, "-m", "specsync", "sync", V1, V2, str(repo), *extra],
        capture_output=True, text=True, env=env)


def test_sync_end_to_end_clean(tmp_path):
    r = _sync(tmp_path / "repo")
    assert r.returncode == 0, r.stdout + r.stderr
    out = r.stdout
    for needle in (
            "ChannelCountChanged at AUDIO.CH: 4 -> 2 channels",
            "FieldRenamed at SENS.CFG: RANGE -> SCALE",
            "AccessChanged at SENS.CALIB: read-write -> read-only",
            "BitfieldResized at CLK.CR.DIV: width 4 -> 6",
            "80/80 passed",
            "surface(transformed) == surface(regenerated): java=True python=True",
            "all outcomes + memory identical",
            "VERDICT: CONSISTENT WITH SPEC"):
        assert needle in out, f"missing: {needle}\n{out}"
    assert "formally" not in out.replace("not formally proven", "")

    report = json.loads((tmp_path / "repo" / "specsync-report.json").read_text())
    assert report["verdict"] == "consistent"
    assert len(report["changeset"]) == 4
    assert {c["kind"] for c in report["changeset"]} == {
        "ChannelCountChanged", "FieldRenamed", "AccessChanged",
        "BitfieldResized"}
    assert len(report["transform_edits"]["java"]) == 4
    assert len(report["transform_edits"]["python"]) == 4
    assert report["verification"]["verdict"] == "consistent"
    assert report["surface_equivalence"] == {"java": True, "python": True}
    assert report["cross_language"]["agree"] is True


def test_sync_with_injected_fault_repairs_and_ends_green(tmp_path):
    r = _sync(tmp_path / "repo", "--inject-fault", "BitfieldResized")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "FAULT INJECTED" in r.stdout
    assert "property violation" in r.stdout
    assert "repair [java] re-projected region REG:CLK.CR" in r.stdout
    assert "VERDICT: CONSISTENT WITH SPEC" in r.stdout
    report = json.loads((tmp_path / "repo" / "specsync-report.json").read_text())
    iters = report["verification"]["iterations"]
    assert len(iters) == 2
    assert iters[0]["repairs"] and not iters[1]["repairs"]
    assert all(rep["change_kind"] == "BitfieldResized"
               for rep in iters[0]["repairs"])


def test_sync_identity_is_a_noop_and_green(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    r = subprocess.run(
        [sys.executable, "-m", "specsync", "sync", V1, V1, str(tmp_path / "repo")],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no semantic changes detected" in r.stdout
    assert "VERDICT: CONSISTENT WITH SPEC" in r.stdout
    report = json.loads((tmp_path / "repo" / "specsync-report.json").read_text())
    assert report["changeset"] == []
    # identity verification still runs the full v1 catalogue
    assert (report["verification"]["iterations"][0]["results"]["java"]["total"]
            == 82)


def test_init_bootstraps_libraries(tmp_path):
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    r = subprocess.run(
        [sys.executable, "-m", "specsync", "init", V1, str(tmp_path / "repo")],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "repo" / "java" / "src" / "com" / "aura" / "device"
            / "Aura.java").exists()
    assert (tmp_path / "repo" / "python" / "aura" / "__init__.py").exists()
