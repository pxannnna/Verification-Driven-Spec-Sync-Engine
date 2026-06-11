"""Compile/run helpers for the Java backend and import helpers for Python.

The jqwik + JUnit platform jars live in tools/javadeps/lib (fetched once via
Maven; see tools/javadeps/pom.xml). Plain javac/java keeps each
verification cycle fast.
"""
from __future__ import annotations

import importlib
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
JAVA_DEPS_DIR = ROOT / "tools" / "javadeps" / "lib"


def java_deps_classpath() -> str:
    jars = sorted(JAVA_DEPS_DIR.glob("*.jar"))
    if not jars:
        raise RuntimeError(
            f"no jars in {JAVA_DEPS_DIR}; run "
            f"`cd tools/javadeps && mvn dependency:copy-dependencies "
            f"-DoutputDirectory=lib`")
    return ":".join(str(j) for j in jars)


def compile_java(src_dirs: list[Path], out_dir: Path,
                 classpath: str | None = None) -> subprocess.CompletedProcess:
    """javac every .java file under src_dirs into out_dir."""
    out_dir.mkdir(parents=True, exist_ok=True)
    files = [str(f) for d in src_dirs for f in sorted(Path(d).rglob("*.java"))]
    if not files:
        raise ValueError(f"no .java files under {src_dirs}")
    cmd = ["javac", "-d", str(out_dir)]
    cp_parts = [str(d) for d in src_dirs]
    if classpath:
        cp_parts.append(classpath)
    cmd += ["-cp", ":".join(cp_parts)]
    cmd += files
    return subprocess.run(cmd, capture_output=True, text=True)


def run_java(main_class: str, classpath: list[Path | str],
             args: list[str] = ()) -> subprocess.CompletedProcess:
    cp = ":".join(str(c) for c in classpath)
    return subprocess.run(["java", "-cp", cp, main_class, *args],
                          capture_output=True, text=True)


def run_junit(classes_dirs: list[Path], include_pattern: str = ".*Properties",
              reports_dir: Path | None = None) -> subprocess.CompletedProcess:
    """Run jqwik/JUnit-platform tests found in classes_dirs via the console
    launcher. Returns the completed process (exit 0 iff all tests passed)."""
    cp = ":".join(str(d) for d in classes_dirs) + ":" + java_deps_classpath()
    cmd = [
        "java", "-jar",
        str(JAVA_DEPS_DIR / "junit-platform-console-standalone-1.10.2.jar"),
        "execute",
        "--class-path", cp,
        "--include-classname", include_pattern,
        "--scan-class-path",
        "--details", "tree",
        "--details-theme", "ascii",
        "--disable-ansi-colors",
        "--disable-banner",
    ]
    if reports_dir is not None:
        cmd += ["--reports-dir", str(reports_dir)]
    return subprocess.run(cmd, capture_output=True, text=True)


def import_generated_python(pkg_root: Path, package: str):
    """Import (or re-import) a generated package from pkg_root."""
    pkg_root = str(Path(pkg_root).resolve())
    # Always (re-)prioritise this root: several different generations of the
    # same package can be imported in one process (surface checks, battery).
    if pkg_root in sys.path:
        sys.path.remove(pkg_root)
    sys.path.insert(0, pkg_root)
    # Drop any previously imported generation of the same package.
    for name in [n for n in list(sys.modules) if n == package
                 or n.startswith(package + ".")]:
        del sys.modules[name]
    importlib.invalidate_caches()
    module = importlib.import_module(package)
    if not module.__file__.startswith(pkg_root):
        raise RuntimeError(
            f"imported {package} from {module.__file__}, expected {pkg_root}")
    return module
