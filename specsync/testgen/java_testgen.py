"""Property catalogue -> runnable jqwik test suite.

The generated suite probes the library *reflectively* (helper class R), so a
surface fault (missing/extra/misnamed method) fails exactly the property tests
that own it instead of breaking compilation of the whole suite — that keeps
failure->change localisation precise in the repair loop.

All expected values (addresses, widths, masks, reset values, counts, member
names) are literals computed by the oracle from the spec; nothing is read back
from the library under test.
"""
from __future__ import annotations

import json
from pathlib import Path

from ..model import Device
from ..oracle import Property, WORD_MAX
from .. import naming as nm

R_JAVA = """\
import java.lang.reflect.InvocationTargetException;
import java.lang.reflect.Method;

/** Reflection probes used by the generated property suite. */
final class R {
    static Object field(Object o, String name) {
        try {
            return o.getClass().getField(name).get(o);
        } catch (ReflectiveOperationException e) {
            throw new AssertionError("missing member '" + name + "' on "
                + o.getClass().getSimpleName(), e);
        }
    }

    static boolean hasField(Object o, String name) {
        try {
            o.getClass().getField(name);
            return true;
        } catch (NoSuchFieldException e) {
            return false;
        }
    }

    static boolean hasMethod(Object o, String name, Class<?>... sig) {
        try {
            o.getClass().getMethod(name, sig);
            return true;
        } catch (NoSuchMethodException e) {
            return false;
        }
    }

    static Object invoke(Object o, String name, Class<?>[] sig, Object... args) {
        Method m;
        try {
            m = o.getClass().getMethod(name, sig);
        } catch (NoSuchMethodException e) {
            throw new AssertionError("missing method '" + name + "' on "
                + o.getClass().getSimpleName(), e);
        }
        try {
            return m.invoke(o, args);
        } catch (IllegalAccessException e) {
            throw new AssertionError(e);
        } catch (InvocationTargetException e) {
            Throwable cause = e.getCause();
            if (cause instanceof RuntimeException) {
                throw (RuntimeException) cause;
            }
            if (cause instanceof Error) {
                throw (Error) cause;
            }
            throw new AssertionError(cause);
        }
    }

    static long callLong(Object o, String name) {
        return ((Number) invoke(o, name, new Class<?>[] {})).longValue();
    }

    static int callInt(Object o, String name) {
        return ((Number) invoke(o, name, new Class<?>[] {})).intValue();
    }

    static void callVoid(Object o, String name, long v) {
        invoke(o, name, new Class<?>[] {long.class}, v);
    }

    static Object chan(Object peripheral, String accessor, int index) {
        return invoke(peripheral, accessor, new Class<?>[] {int.class}, index);
    }
}
"""


def _reg_expr(loc: dict, idx: str = "i") -> str:
    """Java expression reaching a register instance from `dev`."""
    pm = nm.java_peripheral_member(loc["peripheral"])
    rm = nm.java_register_member(loc["register"])
    if loc.get("group"):
        ga = nm.java_group_accessor(loc["group"])
        return (f'R.field(R.chan(R.field(dev, "{pm}"), "{ga}", {idx}), "{rm}")')
    return f'R.field(R.field(dev, "{pm}"), "{rm}")'


def _addr_array(loc: dict) -> str:
    addrs = ", ".join(f"0x{inst['address']:X}L" for inst in loc["instances"])
    return f"long[] addrs = {{{addrs}}};"


def _instance_loop(prop: Property, body: list[str]) -> list[str]:
    """Loop over every spec-derived register instance (channels or single)."""
    loc = prop.params
    lines = ["        " + _addr_array(loc),
             "        for (int i = 0; i < addrs.length; i++) {",
             f"            Object reg = {_reg_expr(loc)};"]
    lines += ["            " + b for b in body]
    lines += ["        }"]
    return lines


def _fresh_dev(device_cls: str) -> list[str]:
    return [f"        SimBus bus = {device_cls}.newSimBus();",
            f"        {device_cls} dev = new {device_cls}(bus);"]


def _gen_method(prop: Property, device_cls: str) -> str:
    k, p = prop.kind, prop.params
    name = prop.test_name
    msg = prop.id
    head_example = f"    @Example\n    void {name}() {{"
    lines: list[str] = []

    if k == "surface.register_exists":
        lines = [head_example] + _fresh_dev(device_cls) + _instance_loop(
            prop, [f'check(reg != null, "{msg}");'])

    elif k == "surface.register_absent":
        pm = nm.java_peripheral_member(p["peripheral"])
        rm = nm.java_register_member(p["register"])
        lines = [head_example] + _fresh_dev(device_cls)
        if p.get("group"):
            ga = nm.java_group_accessor(p["group"])
            lines += [
                f'        Object ch0 = R.chan(R.field(dev, "{pm}"), "{ga}", 0);',
                f'        check(!R.hasField(ch0, "{rm}"), "{msg}");']
        else:
            lines += [
                f'        check(!R.hasField(R.field(dev, "{pm}"), "{rm}"), "{msg}");']

    elif k == "surface.field_exists":
        getter = nm.java_getter(p["field"])
        setter = nm.java_setter(p["field"])
        body = [
            f'check(R.hasMethod(reg, "{getter}") == {str(p["has_getter"]).lower()}, '
            f'"{msg} (getter)");',
            f'check(R.hasMethod(reg, "{setter}", long.class) == '
            f'{str(p["has_setter"]).lower()}, "{msg} (setter)");']
        lines = [head_example] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "surface.field_absent":
        getter = nm.java_getter(p["field"])
        setter = nm.java_setter(p["field"])
        loc = {**p, "instances": p.get("instances")}
        # absence props carry no instances; reach instance 0 / plain register
        pm = nm.java_peripheral_member(p["peripheral"])
        rm = nm.java_register_member(p["register"])
        if p.get("group"):
            ga = nm.java_group_accessor(p["group"])
            reach = f'R.field(R.chan(R.field(dev, "{pm}"), "{ga}", 0), "{rm}")'
        else:
            reach = f'R.field(R.field(dev, "{pm}"), "{rm}")'
        lines = [head_example] + _fresh_dev(device_cls) + [
            f"        Object reg = {reach};",
            f'        check(!R.hasMethod(reg, "{getter}"), "{msg} (getter gone)");',
            f'        check(!R.hasMethod(reg, "{setter}", long.class), '
            f'"{msg} (setter gone)");']

    elif k == "reset.value":
        lines = [head_example,
                 f"        SimBus bus = {device_cls}.newSimBus();",
                 "        " + _addr_array(p),
                 "        for (long a : addrs) {",
                 f'            check(bus.peek(a) == 0x{p["reset_value"]:X}L, "{msg}");',
                 "        }"]

    elif k == "access.read_value":
        head = (f"    @Property(tries = 50)\n    void {name}("
                f"@ForAll @LongRange(min = 0, max = {WORD_MAX}L) long word) {{")
        body = ["bus.init(addrs[i], word);",
                f'check(R.callLong(reg, "read") == word, "{msg}");']
        lines = [head] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "access.read_rejected":
        body = [f'check(!R.hasMethod(reg, "read"), "{msg}");']
        lines = [head_example] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "access.write_accepted":
        head = (f"    @Property(tries = 50)\n    void {name}("
                f"@ForAll @LongRange(min = 0, max = {WORD_MAX}L) long word) {{")
        body = [f'R.callVoid(reg, "write", word);',
                f'check(bus.peek(addrs[i]) == (word & 0x{WORD_MAX:X}L), "{msg}");']
        lines = [head] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "access.write_rejected":
        body = [f'check(!R.hasMethod(reg, "write", long.class), "{msg}");']
        lines = [head_example] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "field.roundtrip":
        getter = nm.java_getter(p["field"])
        setter = nm.java_setter(p["field"])
        head = (f"    @Property(tries = 50)\n    void {name}("
                f"@ForAll @LongRange(min = 0, max = {p['max_value']}L) long v) {{")
        body = [f'R.callVoid(reg, "{setter}", v);',
                f'check(R.callLong(reg, "{getter}") == v, "{msg}");']
        lines = [head] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "field.width_bound":
        setter = nm.java_setter(p["field"])
        head = (f"    @Property(tries = 50)\n    void {name}("
                f"@ForAll @LongRange(min = {p['max_value'] + 1}L, "
                f"max = {WORD_MAX}L) long v) {{")
        body = ["boolean threw = false;",
                f'try {{ R.callVoid(reg, "{setter}", v); }}',
                "catch (IllegalArgumentException e) { threw = true; }",
                f'check(threw, "{msg}");']
        lines = [head] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "field.position":
        setter = nm.java_setter(p["field"])
        mask = p["mask"]
        off = p["bit_offset"]
        head = (f"    @Property(tries = 50)\n    void {name}("
                f"@ForAll @LongRange(min = 0, max = {p['max_value']}L) long v, "
                f"@ForAll @LongRange(min = 0, max = {WORD_MAX}L) long pattern) {{")
        body = ["bus.init(addrs[i], pattern);",
                f'R.callVoid(reg, "{setter}", v);',
                "long after = bus.peek(addrs[i]);",
                f'check((after & ~0x{mask:X}L & 0x{WORD_MAX:X}L) == '
                f'(pattern & ~0x{mask:X}L & 0x{WORD_MAX:X}L), "{msg} (neighbour bits)");',
                f'check(((after & 0x{mask:X}L) >>> {off}) == v, "{msg} (own bits)");']
        lines = [head] + _fresh_dev(device_cls) + _instance_loop(prop, body)

    elif k == "channel.count":
        pm = nm.java_peripheral_member(p["peripheral"])
        ga = nm.java_group_accessor(p["group"])
        count = p["count"]
        rejected = ", ".join(str(i) for i in p["rejected_indices"])
        lines = [head_example] + _fresh_dev(device_cls) + [
            f'        Object periph = R.field(dev, "{pm}");',
            f'        check(R.callInt(periph, "{ga}Count") == {count}, "{msg} (count)");',
            f"        for (int i = 0; i < {count}; i++) {{",
            f'            check(R.chan(periph, "{ga}", i) != null, "{msg} (valid index)");',
            "        }",
            f"        for (int bad : new int[] {{{rejected}}}) {{",
            "            boolean threw = false;",
            f'            try {{ R.chan(periph, "{ga}", bad); }}',
            "            catch (IndexOutOfBoundsException e) { threw = true; }",
            f'            check(threw, "{msg} (rejected index \" + bad + \")");',
            "        }"]

    elif k == "channel.addressing":
        pm = nm.java_peripheral_member(p["peripheral"])
        ga = nm.java_group_accessor(p["group"])
        bases = ", ".join(f"0x{a:X}L" for a in p["base_addresses"])
        lines = [head_example] + _fresh_dev(device_cls) + [
            f"        long[] bases = {{{bases}}};",
            f'        Object periph = R.field(dev, "{pm}");',
            "        for (int i = 0; i < bases.length; i++) {",
            f'            Object ch = R.chan(periph, "{ga}", i);']
        for r in p["registers"]:
            rm = nm.java_register_member(r["register"])
            lines += [
                f'            check(R.callLong(R.field(ch, "{rm}"), "address") == '
                f'bases[i] + 0x{r["address_offset"]:X}L, "{msg} ({r["register"]})");']
        lines += ["        }"]

    else:
        raise ValueError(f"unknown property kind {k}")

    lines.append("    }")
    return "\n".join(lines)


def generate_java_tests(device: Device, properties: list[Property],
                        out_dir: str | Path,
                        class_name: str | None = None) -> dict:
    """Write <out>/[R.java, <ClassName>.java, manifest.json]. Returns manifest."""
    out = Path(out_dir)
    out.mkdir(parents=True, exist_ok=True)
    device_cls = nm.java_device_class(device.name)
    class_name = class_name or f"{device_cls}Properties"
    pkg = nm.java_package(device.name)

    methods = "\n\n".join(_gen_method(pr, device_cls) for pr in properties)
    src = f"""\
// GENERATED property suite derived from spec {device.name} v{device.version}.
// Probes are reflective; every expected literal comes from the spec oracle.
import net.jqwik.api.Example;
import net.jqwik.api.ForAll;
import net.jqwik.api.Property;
import net.jqwik.api.constraints.LongRange;

import {pkg}.SimBus;
import {pkg}.{device_cls};

class {class_name} {{
    static void check(boolean ok, String msg) {{
        if (!ok) {{
            throw new AssertionError(msg);
        }}
    }}

{methods}
}}
"""
    (out / "R.java").write_text(R_JAVA)
    (out / f"{class_name}.java").write_text(src)
    manifest = {
        "language": "java",
        "class_name": class_name,
        "tests": {pr.test_name: pr.id for pr in properties},
    }
    (out / "manifest.json").write_text(json.dumps(manifest, indent=2))
    return manifest
