"""Verification runner + repair loop.

For each language: generate the property suite from the oracle, run it
against the (transformed) library, and parse the results back to property
ids via the suite manifest. On failure, each violated property is localised
to the changeset entry that owns it (longest path-prefix match), and the
repair step re-projects exactly the implicated region(s) from the new
canonical model — a fix that is correct by construction for that region.
The loop re-verifies until green or the iteration cap is hit. Every
iteration is logged in full.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field as dc_field
from pathlib import Path

from .buildtools import compile_java, java_deps_classpath, run_junit
from .changes import Change
from .model import Device
from .oracle import Property, derive_properties, localise
from .testgen.java_testgen import generate_java_tests
from .testgen.python_testgen import generate_python_tests
from .transform.transformer import (repair_target, reproject_file,
                                    reproject_region)

MAX_REPAIR_ITERATIONS = 3


@dataclass
class VerificationResult:
    language: str
    total: int
    passed: int
    failed_properties: list[str]     # property ids
    compile_error: str | None = None
    detail: str = ""

    @property
    def green(self) -> bool:
        return self.compile_error is None and not self.failed_properties

    def to_dict(self) -> dict:
        return {"language": self.language, "total": self.total,
                "passed": self.passed,
                "failed_properties": self.failed_properties,
                "compile_error": self.compile_error, "green": self.green}


def _parse_junit_xml(xml_files: list[Path], manifest: dict) -> tuple[int, list[str]]:
    """Returns (tests_run, failed property ids)."""
    failed: list[str] = []
    run = 0
    for xml_file in xml_files:
        root = ET.parse(str(xml_file)).getroot()
        for case in root.iter("testcase"):
            run += 1
            name = case.get("name", "").split("(")[0].strip()
            if any(child.tag in ("failure", "error") for child in case):
                # jqwik reports prettified display names (underscores
                # rendered as spaces); normalise before manifest lookup.
                pid = (manifest["tests"].get(name)
                       or manifest["tests"].get(name.replace(" ", "_")))
                failed.append(pid or f"unmapped:{name}")
    return run, failed


def run_java_verification(lib_dir: Path, device: Device,
                          properties: list[Property],
                          work_dir: Path) -> VerificationResult:
    work_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = work_dir / "javatests"
    classes = work_dir / "classes"
    reports = work_dir / "reports"
    for d in (tests_dir, classes, reports):
        shutil.rmtree(d, ignore_errors=True)
    manifest = generate_java_tests(device, properties, tests_dir)
    r = compile_java([Path(lib_dir) / "src", tests_dir], classes,
                     classpath=java_deps_classpath())
    if r.returncode != 0:
        return VerificationResult(
            "java", len(properties), 0,
            failed_properties=[p.id for p in properties],
            compile_error=r.stderr[-4000:],
            detail="library + suite failed to compile")
    run = run_junit([classes], reports_dir=reports)
    total, failed = _parse_junit_xml(sorted(reports.glob("TEST-*.xml")),
                                     manifest)
    return VerificationResult("java", total, total - len(failed),
                              failed_properties=sorted(failed),
                              detail=run.stdout[-4000:])


def run_python_verification(lib_dir: Path, device: Device,
                            properties: list[Property],
                            work_dir: Path) -> VerificationResult:
    work_dir.mkdir(parents=True, exist_ok=True)
    tests_dir = work_dir / "pytests"
    shutil.rmtree(tests_dir, ignore_errors=True)
    manifest = generate_python_tests(device, properties, tests_dir, lib_dir)
    xml_path = work_dir / "pytest-report.xml"
    r = subprocess.run(
        [sys.executable, "-m", "pytest", str(tests_dir), "-q",
         "-p", "no:cacheprovider", f"--junitxml={xml_path}"],
        capture_output=True, text=True)
    if not xml_path.exists():
        return VerificationResult(
            "python", len(properties), 0,
            failed_properties=[p.id for p in properties],
            compile_error=r.stdout[-4000:],
            detail="pytest produced no report (collection error)")
    total, failed = _parse_junit_xml([xml_path], manifest)
    return VerificationResult("python", total, total - len(failed),
                              failed_properties=sorted(failed),
                              detail=r.stdout[-4000:])


@dataclass
class RepairAction:
    language: str
    property_id: str
    change_kind: str
    change_path: str
    region: str
    description: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()


@dataclass
class LoopIteration:
    index: int
    results: dict           # language -> VerificationResult.to_dict()
    repairs: list[dict] = dc_field(default_factory=list)

    def to_dict(self) -> dict:
        return {"iteration": self.index, "results": self.results,
                "repairs": self.repairs}


@dataclass
class VerificationReport:
    iterations: list[LoopIteration]
    verdict: str             # "consistent" | "failed"

    @property
    def green(self) -> bool:
        return self.verdict == "consistent"

    def to_dict(self) -> dict:
        return {"verdict": self.verdict,
                "iterations": [i.to_dict() for i in self.iterations]}


def _repair(language: str, lib_dir: Path, device: Device,
            failed_ids: list[str], properties: dict[str, Property],
            changes: list[Change]) -> list[RepairAction]:
    """Localise each failed property to its owning change and re-project the
    implicated regions (each region at most once)."""
    actions: list[RepairAction] = []
    done: set[tuple[str, str]] = set()
    for pid in failed_ids:
        prop = properties.get(pid)
        change = localise(prop, changes) if prop else None
        if change is None:
            # Unattributable failure: re-project every file the changeset
            # touches (conservative recovery; logged as such).
            for c in changes:
                key = ("FILE", c.peripheral)
                if key in done:
                    continue
                done.add(key)
                reproject_file(language, lib_dir, device, c.peripheral)
                actions.append(RepairAction(
                    language, pid, c.kind, c.path, f"FILE:{c.peripheral}",
                    "unattributable failure: re-projected whole peripheral"))
            continue
        target = repair_target(change)
        if target is None:
            key = ("FILE", change.peripheral)
            if key not in done:
                done.add(key)
                reproject_file(language, lib_dir, device, change.peripheral)
                actions.append(RepairAction(
                    language, pid, change.kind, change.path,
                    f"FILE:{change.peripheral}",
                    "re-projected whole peripheral from spec"))
            continue
        kind, path = target
        key = (kind, path)
        if key in done:
            continue
        done.add(key)
        reproject_region(language, lib_dir, device, kind, path)
        actions.append(RepairAction(
            language, pid, change.kind, change.path, f"{kind}:{path}",
            f"re-projected region {kind}:{path} from spec "
            f"(violated {pid}, attributed to {change.describe()})"))
    return actions


def verify_and_repair(lib_dirs: dict[str, Path], device: Device,
                      changes: list[Change], work_dir: Path,
                      max_iterations: int = MAX_REPAIR_ITERATIONS,
                      log=lambda msg: None) -> VerificationReport:
    """Run both language suites against the libraries; on failures, repair
    and re-run. `lib_dirs` maps language -> library root."""
    properties = derive_properties(device, changes)
    by_id = {p.id: p for p in properties}
    iterations: list[LoopIteration] = []

    for i in range(1, max_iterations + 1):
        results: dict[str, VerificationResult] = {}
        for language, lib in lib_dirs.items():
            log(f"iteration {i}: verifying {language} "
                f"({len(properties)} properties)")
            runner = (run_java_verification if language == "java"
                      else run_python_verification)
            results[language] = runner(Path(lib), device, properties,
                                       Path(work_dir) / f"iter{i}_{language}")
            res = results[language]
            log(f"iteration {i}: {language}: {res.passed}/{res.total} passed"
                + (f", {len(res.failed_properties)} property violation(s)"
                   if res.failed_properties else ""))
        it = LoopIteration(
            index=i,
            results={lang: r.to_dict() for lang, r in results.items()})
        iterations.append(it)

        if all(r.green for r in results.values()):
            return VerificationReport(iterations, "consistent")

        for language, res in results.items():
            if res.green:
                continue
            failed = (res.failed_properties if res.compile_error is None
                      else [p.id for p in properties])
            repairs = _repair(language, Path(lib_dirs[language]), device,
                              failed, by_id, changes)
            it.repairs.extend(r.to_dict() for r in repairs)
            for r in repairs:
                log(f"iteration {i}: repair [{language}] {r.description}")

    return VerificationReport(iterations, "failed")
