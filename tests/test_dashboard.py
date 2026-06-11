"""Stage I gate (optional): the dashboard renders one real recorded run into
a self-contained HTML replay containing the diff, the transformations, the
property grid data, the repair loop, and the verdict — with honest wording."""
import json
import os
import subprocess
import sys

import pytest

from specsync.dashboard import render_dashboard

from conftest import ROOT, SPECS


@pytest.fixture(scope="module")
def report(tmp_path_factory):
    """A real fault-injected run (the interesting demo: red -> repair -> green)."""
    repo = tmp_path_factory.mktemp("dash_repo")
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    r = subprocess.run(
        [sys.executable, "-m", "specsync", "sync",
         str(SPECS / "device_v1.svd"), str(SPECS / "device_v2.svd"),
         str(repo), "--inject-fault", "BitfieldResized"],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    return json.loads((repo / "specsync-report.json").read_text())


def test_dashboard_renders_recorded_run(report, tmp_path):
    html = render_dashboard(report)
    # self-contained: report data embedded, no external resources
    assert "prop:field.roundtrip:CLK.CR.DIV" in html
    assert "http://" not in html and "https://" not in html
    # the replay has all five acts
    assert "semantic changeset" in html
    assert "transformations applied" in html
    assert "property grid" in html
    assert "repair loop" in html
    assert "equivalence checks" in html
    # the recorded run's story is present in the embedded data
    embedded = json.loads(html.split("const REPORT = ", 1)[1]
                          .split(";\nconst $", 1)[0])
    assert embedded["verdict"] == "consistent"
    assert len(embedded["verification"]["iterations"]) == 2
    assert embedded["verification"]["iterations"][0]["repairs"]
    assert len(embedded["properties"]) == 80
    # honest language: no claim of formal verification
    lowered = html.lower()
    assert "formally verified" not in lowered
    assert "property-test" in lowered or "property-based" in lowered


def test_dashboard_cli_subcommand(report, tmp_path):
    rp = tmp_path / "specsync-report.json"
    rp.write_text(json.dumps(report))
    env = dict(os.environ, PYTHONPATH=str(ROOT))
    r = subprocess.run(
        [sys.executable, "-m", "specsync", "dashboard", str(rp)],
        capture_output=True, text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    out = tmp_path / "specsync-report.html"
    assert out.exists()
    assert "specsync" in out.read_text()
