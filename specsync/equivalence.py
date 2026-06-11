"""Equivalence checks.

1. Same-language surface equality (Stage E): the observable public surface of
   the *transformed* library must equal that of a *from-scratch* generation of
   the new spec.
   - Java: reflective walk over every reachable public class
     (tools/java/SurfaceDump.java), compared as sorted text.
   - Python: model-guided instance walk that records, per object, the complete
     public method list and class constants (complete lists catch leftover
     extras, model guidance catches missing pieces).

2. Cross-language behavioural equivalence (Stage G): a seeded battery of
   random operations (register read/write, field get/set, in- and
   out-of-range, channel indexing) is executed by both bindings; the outcome
   stream and final bus memory image must match element for element.
"""
from __future__ import annotations

import json
import random
import subprocess
from pathlib import Path

from .buildtools import compile_java, import_generated_python, run_java
from .model import Access, ChannelGroup, Device, Peripheral, Register
from . import naming as nm

TOOLS_JAVA = Path(__file__).resolve().parent.parent / "tools" / "java"


# --- Java surface -----------------------------------------------------------

def java_surface(classes_dir: Path, device: Device,
                 surface_tool_classes: Path) -> str:
    fqn = f"{nm.java_package(device.name)}.{nm.java_device_class(device.name)}"
    r = run_java("SurfaceDump", [surface_tool_classes, classes_dir], [fqn])
    if r.returncode != 0:
        raise RuntimeError(f"SurfaceDump failed: {r.stderr}")
    return r.stdout


def compile_surface_tool(out_dir: Path) -> Path:
    r = compile_java([TOOLS_JAVA], out_dir)
    if r.returncode != 0:
        raise RuntimeError(f"SurfaceDump compile failed: {r.stderr}")
    return out_dir


# --- Python surface ----------------------------------------------------------

def _obj_record(obj) -> dict:
    cls = type(obj)
    return {
        "class": cls.__name__,
        "methods": sorted(n for n in dir(cls)
                          if not n.startswith("_")
                          and callable(getattr(cls, n, None))),
        "consts": {n: getattr(cls, n) for n in dir(cls)
                   if n.isupper() and isinstance(getattr(cls, n), int)},
    }


def python_surface(lib_root: Path, device: Device) -> dict:
    pkg = nm.py_package(device.name)
    module = import_generated_python(lib_root, pkg)
    dev_cls = getattr(module, nm.py_device_class(device.name))
    dev = dev_cls(dev_cls.new_sim_bus())
    surface: dict = {"device": _obj_record(dev), "peripherals": {}}
    for p in device.peripherals:
        pobj = getattr(dev, nm.py_peripheral_member(p.name))
        prec = _obj_record(pobj)
        prec["registers"] = {
            r.name: _obj_record(getattr(pobj, nm.py_register_member(r.name)))
            for r in p.registers}
        prec["groups"] = {}
        for g in p.channel_groups:
            acc = nm.py_group_accessor(g.name)
            count = getattr(pobj, f"{acc}_count")()
            blocks = [getattr(pobj, acc)(i) for i in range(count)]
            prec["groups"][g.name] = {
                "count": count,
                "blocks": [
                    {r.name: _obj_record(getattr(b, nm.py_register_member(r.name)))
                     for r in g.registers}
                    for b in blocks],
            }
        surface["peripherals"][p.name] = prec
    return surface


# --- Cross-language behavioural battery --------------------------------------

def generate_battery(device: Device, seed: int = 20260611,
                     ops_per_target: int = 6) -> list[dict]:
    """Deterministic op battery derived from the spec: for every register
    instance, a mix of reads, writes, field gets/sets (in- and out-of-range),
    and for every group an indexing sweep including invalid indices."""
    rng = random.Random(seed)
    ops: list[dict] = []

    def reg_ops(per: Peripheral, g: ChannelGroup | None, chan: int | None,
                r: Register) -> None:
        loc = {"peripheral": per.name, "group": g.name if g else None,
               "channel": chan, "register": r.name}
        for _ in range(ops_per_target):
            choices = ["read", "write"]
            if r.fields:
                choices += ["get", "set", "set_oob"]
            kind = rng.choice(choices)
            if kind == "read":
                ops.append({"op": "read", **loc})
            elif kind == "write":
                ops.append({"op": "write", **loc,
                            "value": rng.randrange(0, 1 << 32)})
            else:
                f = rng.choice(r.fields)
                if kind == "get":
                    ops.append({"op": "get", **loc, "field": f.name})
                elif kind == "set":
                    ops.append({"op": "set", **loc, "field": f.name,
                                "value": rng.randrange(0, f.max_value + 1)})
                else:
                    ops.append({"op": "set", **loc, "field": f.name,
                                "value": rng.randrange(f.max_value + 1,
                                                       1 << 32)})

    for per in device.peripherals:
        for g in per.channel_groups:
            for i in range(g.count):
                for r in g.registers:
                    reg_ops(per, g, i, r)
            for bad in (-1, g.count, g.count + 1):
                ops.append({"op": "channel_index", "peripheral": per.name,
                            "group": g.name, "channel": bad})
        for r in per.registers:
            reg_ops(per, None, None, r)
    return ops


def run_python_battery(lib_root: Path, device: Device,
                       ops: list[dict]) -> dict:
    """Execute the battery against the Python binding. Outcomes:
    {"value": n} | {"outcome": "REJECTED_RANGE"} | {"outcome": "REJECTED_INDEX"}
    | {"outcome": "NO_METHOD"} | {"outcome": "OK"}."""
    pkg = nm.py_package(device.name)
    module = import_generated_python(lib_root, pkg)
    dev_cls = getattr(module, nm.py_device_class(device.name))
    bus = dev_cls.new_sim_bus()
    dev = dev_cls(bus)
    results = []
    for op in ops:
        pobj = getattr(dev, nm.py_peripheral_member(op["peripheral"]))
        if op["op"] == "channel_index":
            acc = nm.py_group_accessor(op["group"])
            try:
                getattr(pobj, acc)(op["channel"])
                results.append({"outcome": "OK"})
            except IndexError:
                results.append({"outcome": "REJECTED_INDEX"})
            continue
        owner = (getattr(pobj, nm.py_group_accessor(op["group"]))(op["channel"])
                 if op["group"] is not None else pobj)
        reg = getattr(owner, nm.py_register_member(op["register"]))
        if op["op"] == "read":
            if not hasattr(reg, "read"):
                results.append({"outcome": "NO_METHOD"})
            else:
                results.append({"value": reg.read()})
        elif op["op"] == "write":
            if not hasattr(reg, "write"):
                results.append({"outcome": "NO_METHOD"})
            else:
                reg.write(op["value"])
                results.append({"outcome": "OK"})
        elif op["op"] == "get":
            m = nm.py_getter(op["field"])
            if not hasattr(reg, m):
                results.append({"outcome": "NO_METHOD"})
            else:
                results.append({"value": getattr(reg, m)()})
        elif op["op"] == "set":
            m = nm.py_setter(op["field"])
            if not hasattr(reg, m):
                results.append({"outcome": "NO_METHOD"})
            else:
                try:
                    getattr(reg, m)(op["value"])
                    results.append({"outcome": "OK"})
                except ValueError:
                    results.append({"outcome": "REJECTED_RANGE"})
    memory = {str(k): v for k, v in bus.dump().items()}
    return {"results": results, "memory": memory}


def generate_java_battery_runner(device: Device, ops: list[dict],
                                 out_dir: Path) -> Path:
    """Emit BatteryRunner.java with the op sequence compiled in (avoids any
    JSON parsing dependency in Java). Prints the same JSON document shape as
    run_python_battery."""
    pkg = nm.java_package(device.name)
    dev_cls = nm.java_device_class(device.name)
    lines: list[str] = []
    for op in ops:
        pm = nm.java_peripheral_member(op["peripheral"])
        if op["op"] == "channel_index":
            ga = nm.java_group_accessor(op["group"])
            lines.append(
                f'channelIndex(dev.{pm}, "{ga}", {op["channel"]});')
            continue
        if op["group"] is not None:
            ga = nm.java_group_accessor(op["group"])
            owner = f'R.chan(dev.{pm}, "{ga}", {op["channel"]})'
        else:
            owner = f"dev.{pm}"
        reg = f'R.field({owner}, "{nm.java_register_member(op["register"])}")'
        if op["op"] == "read":
            lines.append(f'read({reg});')
        elif op["op"] == "write":
            lines.append(f'write({reg}, {op["value"]}L);')
        elif op["op"] == "get":
            lines.append(f'get({reg}, "{nm.java_getter(op["field"])}");')
        elif op["op"] == "set":
            lines.append(f'set({reg}, "{nm.java_setter(op["field"])}", '
                         f'{op["value"]}L);')
    body = "\n        ".join(lines)
    src = f"""\
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

import {pkg}.SimBus;
import {pkg}.{dev_cls};

/** GENERATED battery runner: executes a fixed op sequence, prints JSON. */
public final class BatteryRunner {{
    static final List<String> out = new ArrayList<>();
    static SimBus bus;

    public static void main(String[] args) {{
        bus = {dev_cls}.newSimBus();
        {dev_cls} dev = new {dev_cls}(bus);
        {body}
        StringBuilder sb = new StringBuilder();
        sb.append("{{\\"results\\": [");
        for (int i = 0; i < out.size(); i++) {{
            if (i > 0) {{
                sb.append(", ");
            }}
            sb.append(out.get(i));
        }}
        sb.append("], \\"memory\\": {{");
        boolean first = true;
        for (Map.Entry<Long, Long> e : bus.dump().entrySet()) {{
            if (!first) {{
                sb.append(", ");
            }}
            first = false;
            sb.append("\\"").append(e.getKey()).append("\\": ")
              .append(e.getValue());
        }}
        sb.append("}}}}");
        System.out.println(sb);
    }}

    static void read(Object reg) {{
        if (!R.hasMethod(reg, "read")) {{
            out.add("{{\\"outcome\\": \\"NO_METHOD\\"}}");
        }} else {{
            out.add("{{\\"value\\": " + R.callLong(reg, "read") + "}}");
        }}
    }}

    static void write(Object reg, long v) {{
        if (!R.hasMethod(reg, "write", long.class)) {{
            out.add("{{\\"outcome\\": \\"NO_METHOD\\"}}");
        }} else {{
            R.callVoid(reg, "write", v);
            out.add("{{\\"outcome\\": \\"OK\\"}}");
        }}
    }}

    static void get(Object reg, String getter) {{
        if (!R.hasMethod(reg, getter)) {{
            out.add("{{\\"outcome\\": \\"NO_METHOD\\"}}");
        }} else {{
            out.add("{{\\"value\\": " + R.callLong(reg, getter) + "}}");
        }}
    }}

    static void set(Object reg, String setter, long v) {{
        if (!R.hasMethod(reg, setter, long.class)) {{
            out.add("{{\\"outcome\\": \\"NO_METHOD\\"}}");
            return;
        }}
        try {{
            R.callVoid(reg, setter, v);
            out.add("{{\\"outcome\\": \\"OK\\"}}");
        }} catch (IllegalArgumentException e) {{
            out.add("{{\\"outcome\\": \\"REJECTED_RANGE\\"}}");
        }}
    }}

    static void channelIndex(Object periph, String accessor, int index) {{
        try {{
            R.chan(periph, accessor, index);
            out.add("{{\\"outcome\\": \\"OK\\"}}");
        }} catch (IndexOutOfBoundsException e) {{
            out.add("{{\\"outcome\\": \\"REJECTED_INDEX\\"}}");
        }}
    }}
}}
"""
    out_dir.mkdir(parents=True, exist_ok=True)
    path = out_dir / "BatteryRunner.java"
    path.write_text(src)
    return path


def run_java_battery(classes_dirs: list[Path]) -> dict:
    r = run_java("BatteryRunner", classes_dirs)
    if r.returncode != 0:
        raise RuntimeError(f"BatteryRunner failed: {r.stderr}")
    return json.loads(r.stdout)
