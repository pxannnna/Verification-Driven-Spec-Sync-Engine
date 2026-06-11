"""Property catalogue -> runnable hypothesis/pytest suite.

Mirror of the Java test generator: getattr-based probes, spec-derived literals
only, one test function per property, manifest mapping test name -> property
id for failure localisation.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..model import Device
from ..oracle import Property, WORD_MAX
from .. import naming as nm


def _reg_expr(p: dict, idx: str = "i") -> str:
    pm = nm.py_peripheral_member(p["peripheral"])
    rm = nm.py_register_member(p["register"])
    if p.get("group"):
        ga = nm.py_group_accessor(p["group"])
        return f"getattr(dev.{pm}.{ga}({idx}), {rm!r})"
    return f"getattr(dev.{pm}, {rm!r})"


def _addrs(p: dict) -> str:
    return "[" + ", ".join(f"0x{i['address']:X}" for i in p["instances"]) + "]"


def _fresh(device_cls: str) -> list[str]:
    return [f"    bus = {device_cls}.new_sim_bus()",
            f"    dev = {device_cls}(bus)"]


def _instance_loop(p: dict, body: list[str]) -> list[str]:
    lines = [f"    addrs = {_addrs(p)}",
             "    for i, addr in enumerate(addrs):",
             f"        reg = {_reg_expr(p)}"]
    lines += ["        " + b for b in body]
    return lines


def _gen_test(prop: Property, device_cls: str) -> str:
    k, p = prop.kind, prop.params
    name = f"test_{prop.test_name}"
    msg = prop.id
    deco: list[str] = []
    args = ""
    lines: list[str] = []

    if k == "surface.register_exists":
        lines = _fresh(device_cls) + _instance_loop(
            p, [f"assert reg is not None, {msg!r}"])

    elif k == "surface.register_absent":
        pm = nm.py_peripheral_member(p["peripheral"])
        rm = nm.py_register_member(p["register"])
        lines = _fresh(device_cls)
        if p.get("group"):
            ga = nm.py_group_accessor(p["group"])
            lines += [f"    owner = dev.{pm}.{ga}(0)"]
        else:
            lines += [f"    owner = dev.{pm}"]
        lines += [f"    assert not hasattr(owner, {rm!r}), {msg!r}"]

    elif k == "surface.field_exists":
        getter = nm.py_getter(p["field"])
        setter = nm.py_setter(p["field"])
        body = [
            f"assert hasattr(reg, {getter!r}) == {p['has_getter']}, {msg!r}",
            f"assert hasattr(reg, {setter!r}) == {p['has_setter']}, {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "surface.field_absent":
        getter = nm.py_getter(p["field"])
        setter = nm.py_setter(p["field"])
        pm = nm.py_peripheral_member(p["peripheral"])
        rm = nm.py_register_member(p["register"])
        if p.get("group"):
            ga = nm.py_group_accessor(p["group"])
            reach = f"getattr(dev.{pm}.{ga}(0), {rm!r})"
        else:
            reach = f"getattr(dev.{pm}, {rm!r})"
        lines = _fresh(device_cls) + [
            f"    reg = {reach}",
            f"    assert not hasattr(reg, {getter!r}), {msg!r}",
            f"    assert not hasattr(reg, {setter!r}), {msg!r}"]

    elif k == "reset.value":
        lines = [f"    bus = {device_cls}.new_sim_bus()",
                 f"    addrs = {_addrs(p)}",
                 "    for addr in addrs:",
                 f"        assert bus.peek(addr) == 0x{p['reset_value']:X}, {msg!r}"]

    elif k == "access.read_value":
        deco = [f"@given(word=st.integers(min_value=0, max_value=0x{WORD_MAX:X}))"]
        args = "word"
        body = ["bus.init(addr, word)",
                f"assert reg.read() == word, {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "access.read_rejected":
        body = [f"assert not hasattr(reg, 'read'), {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "access.write_accepted":
        deco = [f"@given(word=st.integers(min_value=0, max_value=0x{WORD_MAX:X}))"]
        args = "word"
        body = ["reg.write(word)",
                f"assert bus.peek(addr) == word & 0x{WORD_MAX:X}, {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "access.write_rejected":
        body = [f"assert not hasattr(reg, 'write'), {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "field.roundtrip":
        getter = nm.py_getter(p["field"])
        setter = nm.py_setter(p["field"])
        deco = [f"@given(v=st.integers(min_value=0, max_value={p['max_value']}))"]
        args = "v"
        body = [f"getattr(reg, {setter!r})(v)",
                f"assert getattr(reg, {getter!r})() == v, {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "field.width_bound":
        setter = nm.py_setter(p["field"])
        deco = [f"@given(v=st.integers(min_value={p['max_value'] + 1}, "
                f"max_value=0x{WORD_MAX:X}))"]
        args = "v"
        body = ["with pytest.raises(ValueError):",
                f"    getattr(reg, {setter!r})(v)"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "field.position":
        setter = nm.py_setter(p["field"])
        mask = p["mask"]
        off = p["bit_offset"]
        deco = [f"@given(v=st.integers(min_value=0, max_value={p['max_value']}),",
                f"       pattern=st.integers(min_value=0, max_value=0x{WORD_MAX:X}))"]
        args = "v, pattern"
        body = ["bus.init(addr, pattern)",
                f"getattr(reg, {setter!r})(v)",
                "after = bus.peek(addr)",
                f"assert after & ~0x{mask:X} & 0x{WORD_MAX:X} == "
                f"pattern & ~0x{mask:X} & 0x{WORD_MAX:X}, {msg!r}",
                f"assert (after & 0x{mask:X}) >> {off} == v, {msg!r}"]
        lines = _fresh(device_cls) + _instance_loop(p, body)

    elif k == "channel.count":
        pm = nm.py_peripheral_member(p["peripheral"])
        ga = nm.py_group_accessor(p["group"])
        count = p["count"]
        lines = _fresh(device_cls) + [
            f"    assert dev.{pm}.{ga}_count() == {count}, {msg!r}",
            f"    for i in range({count}):",
            f"        assert dev.{pm}.{ga}(i) is not None, {msg!r}",
            f"    for bad in {p['rejected_indices']!r}:",
            "        with pytest.raises(IndexError):",
            f"            dev.{pm}.{ga}(bad)"]

    elif k == "channel.addressing":
        pm = nm.py_peripheral_member(p["peripheral"])
        ga = nm.py_group_accessor(p["group"])
        bases = "[" + ", ".join(f"0x{a:X}" for a in p["base_addresses"]) + "]"
        lines = _fresh(device_cls) + [
            f"    bases = {bases}",
            "    for i, base in enumerate(bases):",
            f"        ch = dev.{pm}.{ga}(i)"]
        for r in p["registers"]:
            rm = nm.py_register_member(r["register"])
            lines += [
                f"        assert getattr(ch, {rm!r}).address == "
                f"base + 0x{r['address_offset']:X}, {msg!r}"]

    else:
        raise ValueError(f"unknown property kind {k}")

    src = "\n".join(deco) + ("\n" if deco else "")
    src += f"def {name}({args}):\n" + "\n".join(lines) + "\n"
    return src


CONFTEST_PY = """\
import sys

sys.path.insert(0, {lib_root!r})

from hypothesis import settings

settings.register_profile("specsync", deadline=None, max_examples=50)
settings.load_profile("specsync")
"""


def generate_python_tests(device: Device, properties: list[Property],
                          out_dir: str | Path, lib_root: str | Path) -> dict:
    """Write <out>/[conftest.py, test_properties.py, manifest.json]."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    device_cls = nm.py_device_class(device.name)
    pkg = nm.py_package(device.name)

    tests = "\n\n".join(_gen_test(pr, device_cls) for pr in properties)
    src = f"""\
# GENERATED property suite derived from spec {device.name} v{device.version}.
# Probes use getattr; every expected literal comes from the spec oracle.
import pytest
from hypothesis import given, strategies as st

from {pkg} import {device_cls}


{tests}"""
    (out / "test_properties.py").write_text(src)
    (out / "conftest.py").write_text(
        CONFTEST_PY.format(lib_root=str(Path(lib_root).resolve())))
    manifest = {
        "language": "python",
        "module": "test_properties",
        "tests": {f"test_{pr.test_name}": pr.id for pr in properties},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest
