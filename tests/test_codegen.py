"""Stage C gate: generate Java + Python libraries from v1; Java compiles and a
smoke program drives a register write/read; Python imports and does the same.
Also checks the access surface rules (RO => no write, WO => no read)."""
import subprocess

import pytest

from specsync.buildtools import compile_java, import_generated_python, run_java
from specsync.codegen.java_gen import generate_java
from specsync.codegen.python_gen import generate_python
from specsync.svd_parser import parse_svd

from conftest import SPECS

SMOKE_JAVA = """\
import com.aura.device.*;

public class Smoke {
    public static void main(String[] args) {
        SimBus bus = Aura.newSimBus();
        Aura dev = new Aura(bus);
        // reset values visible through typed reads
        check(dev.sysctl.id.read() == 0xA100L, "ID reset");
        check(dev.audio.master.read() == 0x80L, "MASTER reset");
        // register write/read
        dev.sens.cfg.write(0x15L);
        check(dev.sens.cfg.read() == 0x15L, "CFG write/read");
        // field set/get with read-modify-write
        dev.audio.ch(2).ctrl.setGain(9L);
        check(dev.audio.ch(2).ctrl.getGain() == 9L, "GAIN field");
        check(bus.peek(0x40000000L + 2 * 0x10L) == (9L << 1), "GAIN address");
        // width validation
        boolean threw = false;
        try { dev.audio.ch(0).ctrl.setGain(16L); } catch (IllegalArgumentException e) { threw = true; }
        check(threw, "GAIN width rejection");
        // channel count
        check(dev.audio.chCount() == 4, "channel count");
        System.out.println("SMOKE OK");
    }

    static void check(boolean ok, String what) {
        if (!ok) { System.out.println("SMOKE FAIL: " + what); System.exit(1); }
    }
}
"""


@pytest.fixture(scope="module")
def v1():
    return parse_svd(SPECS / "device_v1.svd")


@pytest.fixture(scope="module")
def java_lib(v1, tmp_path_factory):
    out = tmp_path_factory.mktemp("java_v1")
    generate_java(v1, out)
    return out


@pytest.fixture(scope="module")
def py_lib(v1, tmp_path_factory):
    out = tmp_path_factory.mktemp("py_v1")
    generate_python(v1, out)
    return out


def test_java_compiles_and_smoke_passes(java_lib, tmp_path):
    smoke = java_lib / "src" / "Smoke.java"
    smoke.write_text(SMOKE_JAVA)
    classes = tmp_path / "classes"
    result = compile_java([java_lib / "src"], classes)
    assert result.returncode == 0, result.stderr
    run = run_java("Smoke", [classes])
    assert run.returncode == 0, run.stdout + run.stderr
    assert "SMOKE OK" in run.stdout


def test_java_access_surface(java_lib):
    """RO registers expose no write(); WO registers expose no read()."""
    sens = (java_lib / "src" / "com" / "aura" / "device" /
            "SensPeripheral.java").read_text()
    sysctl = (java_lib / "src" / "com" / "aura" / "device" /
              "SysctlPeripheral.java").read_text()

    def region(src, marker):
        start = src.index(f"// region:REG:{marker}")
        end = src.index(f"// endregion:REG:{marker}")
        return src[start:end]

    data = region(sens, "SENS.DATA")
    assert "public long read()" in data
    assert "public void write(" not in data
    reset = region(sysctl, "SYSCTL.RESET")
    assert "public void write(" in reset
    assert "public long read()" not in reset


def test_python_imports_and_smoke_passes(py_lib):
    aura = import_generated_python(py_lib, "aura")
    bus = aura.Aura.new_sim_bus()
    dev = aura.Aura(bus)
    assert dev.sysctl.id.read() == 0xA100
    assert dev.audio.master.read() == 0x80
    dev.sens.cfg.write(0x15)
    assert dev.sens.cfg.read() == 0x15
    dev.audio.ch(2).ctrl.set_gain(9)
    assert dev.audio.ch(2).ctrl.get_gain() == 9
    assert bus.peek(0x40000000 + 2 * 0x10) == 9 << 1
    with pytest.raises(ValueError):
        dev.audio.ch(0).ctrl.set_gain(16)
    assert dev.audio.ch_count() == 4
    with pytest.raises(IndexError):
        dev.audio.ch(4)


def test_python_access_surface(py_lib):
    aura = import_generated_python(py_lib, "aura")
    dev = aura.Aura(aura.Aura.new_sim_bus())
    assert not hasattr(dev.sens.data, "write")
    assert hasattr(dev.sens.data, "read")
    assert not hasattr(dev.sysctl.reset, "read")
    assert hasattr(dev.sysctl.reset, "write")
    # CALIB is RW in v1: both present
    assert hasattr(dev.sens.calib, "write")
    assert hasattr(dev.sens.calib, "set_offset")
