"""specsync CLI.

    python -m specsync init <spec.svd> <repo>
        Generate the Java + Python libraries from a spec (bootstrap).

    python -m specsync sync <old.svd> <new.svd> <repo> [options]
        Run the full pipeline: parse -> diff -> transform -> verify (property
        suites, repair loop) -> equivalence (transformed == regenerated
        surface; cross-language battery) -> report.

Exit code 0 iff the final verdict is "consistent with spec" (property-tested;
see README for exactly what that does and does not mean).
"""
from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
import time
from pathlib import Path

from .buildtools import compile_java
from .codegen.java_gen import generate_java
from .codegen.python_gen import generate_python
from .differ import diff_devices
from .equivalence import (compile_surface_tool, generate_battery,
                          generate_java_battery_runner, java_surface,
                          python_surface, run_java_battery,
                          run_python_battery)
from .runner import verify_and_repair
from .svd_parser import parse_svd
from .testgen.java_testgen import R_JAVA
from .transform.transformer import transform

JAVA = "java"
PYTHON = "python"


def _say(msg: str) -> None:
    print(msg, flush=True)


def cmd_init(args) -> int:
    device = parse_svd(args.spec)
    repo = Path(args.repo)
    generate_java(device, repo / JAVA)
    generate_python(device, repo / PYTHON)
    _say(f"generated Java + Python libraries for {device.name} "
         f"v{device.version} under {repo}/")
    return 0


def _check_surface_equivalence(repo: Path, new_device, report: dict,
                               work: Path) -> bool:
    """Transformed library surface must equal a from-scratch projection."""
    regen = work / "regen"
    generate_java(new_device, regen / JAVA)
    generate_python(new_device, regen / PYTHON)

    tool = compile_surface_tool(work / "surface_tool")
    ok = True
    c_tx, c_regen = work / "c_tx", work / "c_regen"
    for src, out in ((repo / JAVA, c_tx), (regen / JAVA, c_regen)):
        r = compile_java([src / "src"], out)
        if r.returncode != 0:
            report["surface_equivalence"] = {
                "java": False, "python": None,
                "error": f"compile failed: {r.stderr[-2000:]}"}
            return False
    java_ok = (java_surface(c_tx, new_device, tool)
               == java_surface(c_regen, new_device, tool))
    py_ok = (python_surface(repo / PYTHON, new_device)
             == python_surface(regen / PYTHON, new_device))
    report["surface_equivalence"] = {"java": java_ok, "python": py_ok}
    _say(f"  surface(transformed) == surface(regenerated): "
         f"java={java_ok} python={py_ok}")
    return java_ok and py_ok


def _check_cross_language(repo: Path, new_device, report: dict,
                          work: Path) -> bool:
    ops = generate_battery(new_device)
    harness = work / "battery"
    generate_java_battery_runner(new_device, ops, harness)
    (harness / "R.java").write_text(R_JAVA)
    classes = work / "battery_classes"
    r = compile_java([repo / JAVA / "src", harness], classes)
    if r.returncode != 0:
        report["cross_language"] = {"ops": len(ops), "agree": False,
                                    "error": r.stderr[-2000:]}
        return False
    jout = run_java_battery([classes])
    pout = run_python_battery(repo / PYTHON, new_device, ops)
    mismatches = [
        {"index": i, "op": ops[i], "java": j, "python": p}
        for i, (j, p) in enumerate(zip(jout["results"], pout["results"]))
        if j != p]
    mem_ok = jout["memory"] == pout["memory"]
    agree = not mismatches and mem_ok
    report["cross_language"] = {
        "ops": len(ops), "agree": agree,
        "outcome_mismatches": mismatches[:10],
        "memory_identical": mem_ok}
    _say(f"  cross-language battery: {len(ops)} ops, "
         f"{'all outcomes + memory identical' if agree else 'MISMATCH'}")
    return agree


def cmd_sync(args) -> int:
    t0 = time.time()
    old = parse_svd(args.old_spec)
    new = parse_svd(args.new_spec)
    repo = Path(args.repo)
    report: dict = {
        "old_spec": {"file": str(args.old_spec), "name": old.name,
                     "version": old.version},
        "new_spec": {"file": str(args.new_spec), "name": new.name,
                     "version": new.version},
    }

    _say(f"== specsync: {old.name} v{old.version} -> v{new.version} ==")

    if not (repo / JAVA).exists() or not (repo / PYTHON).exists():
        _say(f"[0/5] no existing libraries in {repo}; bootstrapping from "
             f"{args.old_spec}")
        generate_java(old, repo / JAVA)
        generate_python(old, repo / PYTHON)

    _say("[1/5] semantic diff")
    changes = diff_devices(old, new)
    report["changeset"] = [c.to_dict() for c in changes]
    if not changes:
        _say("  no semantic changes detected")
    for c in changes:
        _say(f"  * {c.describe()}")

    _say("[2/5] transforming existing libraries (targeted region edits)")
    if args.inject_fault:
        _say(f"  !! fault injection enabled: transformer will mis-apply "
             f"{args.inject_fault}")
    edits = {}
    for lang in (JAVA, PYTHON):
        lang_edits = transform(lang, repo / lang, old, new, changes,
                               inject_fault=args.inject_fault)
        edits[lang] = [e.to_dict() for e in lang_edits]
        for e in lang_edits:
            _say(f"  [{lang}] {Path(e.file).name}: {e.action}")
    report["transform_edits"] = edits

    from .oracle import derive_properties
    report["properties"] = [
        {"id": p.id, "kind": p.kind, "path": p.path,
         "description": p.description}
        for p in derive_properties(new, changes)]

    _say(f"[3/5] verification: deriving oracle, generating property suites, "
         f"running (repair loop capped at {args.max_iterations})")
    with tempfile.TemporaryDirectory(prefix="specsync_") as tmp:
        work = Path(tmp)
        vreport = verify_and_repair(
            {JAVA: repo / JAVA, PYTHON: repo / PYTHON}, new, changes,
            work / "verify", max_iterations=args.max_iterations,
            log=lambda m: _say(f"  {m}"))
        report["verification"] = vreport.to_dict()

        _say("[4/5] equivalence checks")
        surface_ok = _check_surface_equivalence(repo, new, report,
                                                work / "surface")
        battery_ok = _check_cross_language(repo, new, report,
                                           work / "battery_work")

    consistent = vreport.green and surface_ok and battery_ok
    report["verdict"] = "consistent" if consistent else "failed"
    report["elapsed_seconds"] = round(time.time() - t0, 1)

    out = Path(args.report) if args.report else repo / "specsync-report.json"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2))

    _say("[5/5] verdict")
    n_props = (report["verification"]["iterations"][0]["results"]
               [JAVA]["total"]) if vreport.iterations else 0
    repairs = sum(len(i.repairs) for i in vreport.iterations)
    _say(f"  changes applied : {len(changes)}")
    _say(f"  properties      : {n_props} per language, derived from spec")
    _say(f"  repair loop     : {len(vreport.iterations)} iteration(s), "
         f"{repairs} repair(s)")
    _say(f"  report          : {out}")
    if consistent:
        _say(f"  VERDICT: CONSISTENT WITH SPEC — all derived properties hold "
             f"in both languages, transformed == regenerated on observable "
             f"surface, cross-language battery agrees (property-tested, "
             f"not formally proven)")
        return 0
    _say("  VERDICT: FAILED — see report for unresolved violations")
    return 1


def cmd_dashboard(args) -> int:
    from .dashboard import write_dashboard
    out = (Path(args.out) if args.out
           else Path(args.report).with_suffix(".html"))
    write_dashboard(args.report, out)
    _say(f"dashboard written to {out} — open it in a browser")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="specsync", description=__doc__)
    sub = ap.add_subparsers(dest="command", required=True)

    p_init = sub.add_parser("init", help="generate libraries from a spec")
    p_init.add_argument("spec")
    p_init.add_argument("repo")
    p_init.set_defaults(fn=cmd_init)

    p_sync = sub.add_parser("sync", help="sync libraries to a new spec and "
                                         "verify the result")
    p_sync.add_argument("old_spec")
    p_sync.add_argument("new_spec")
    p_sync.add_argument("repo")
    p_sync.add_argument("--max-iterations", type=int, default=3,
                        help="repair loop cap (default 3)")
    p_sync.add_argument("--inject-fault", default=None,
                        metavar="CHANGE_KIND",
                        help="deliberately mis-apply one change-type to "
                             "demonstrate the catch->localise->repair loop "
                             "(e.g. BitfieldResized)")
    p_sync.add_argument("--report", default=None,
                        help="report JSON path (default <repo>/specsync-"
                             "report.json)")
    p_sync.set_defaults(fn=cmd_sync)

    p_dash = sub.add_parser("dashboard", help="render a run report as a "
                                              "self-contained HTML replay")
    p_dash.add_argument("report")
    p_dash.add_argument("-o", "--out", default=None,
                        help="output HTML path (default alongside report)")
    p_dash.set_defaults(fn=cmd_dashboard)

    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    sys.exit(main())
