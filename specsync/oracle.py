"""Oracle deriver: canonical model -> ground-truth property catalogue.

Every property is derived from the *spec*, never from the generated code:
expected addresses, widths, masks, reset values and surface names are computed
here from the model and embedded as literals into the generated tests. The
generated library is correct exactly when it satisfies all of them.

When a changeset is supplied (sync runs), additional *absence* properties are
derived from it: renamed/removed fields must not be reachable under their old
names, removed registers must be gone, and removed channel indices must be
rejected. Each property also records which change-path owns it implicitly via
its own path; the runner uses longest-prefix matching for localisation.

This is property-based checking, not formal verification: the catalogue plus
the generated jqwik/hypothesis tests constitute the oracle.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

from .changes import (Change, ChannelCountChanged, FieldRemoved, FieldRenamed,
                      RegisterRemoved)
from .model import Access, ChannelGroup, Device, Field, Peripheral, Register
from . import naming as nm

WORD_MAX = 0xFFFFFFFF


@dataclass(frozen=True)
class Property:
    id: str            # e.g. "prop:field.width_bound:CLK.CR.DIV"
    kind: str          # e.g. "field.width_bound"
    path: str          # model path, e.g. "CLK.CR.DIV"
    description: str
    params: dict = dc_field(default_factory=dict, compare=True, hash=False)

    @property
    def test_name(self) -> str:
        """Stable identifier usable as a method name in both languages."""
        return (self.kind + "_" + self.path).replace(".", "_")

    def to_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "path": self.path,
                "description": self.description, "params": self.params}

    @staticmethod
    def from_dict(d: dict) -> "Property":
        return Property(d["id"], d["kind"], d["path"], d["description"],
                        d["params"])


def _prop(kind: str, path: str, description: str, **params) -> Property:
    return Property(id=f"prop:{kind}:{path}", kind=kind, path=path,
                    description=description, params=params)


def _register_properties(p: Peripheral, g: ChannelGroup | None,
                         r: Register) -> list[Property]:
    """Properties for one register; for channel-group registers the property
    quantifies over every channel instance (spec-derived address list)."""
    if g is None:
        path = f"{p.name}.{r.name}"
        addresses = [p.base_address + r.address_offset]
        instances = [{"channel": None, "address": a} for a in addresses]
    else:
        path = f"{p.name}.{g.name}.{r.name}"
        addresses = [p.base_address + g.address_offset + i * g.stride
                     + r.address_offset for i in range(g.count)]
        instances = [{"channel": i, "address": a}
                     for i, a in enumerate(addresses)]
    loc = {"peripheral": p.name, "group": g.name if g else None,
           "register": r.name, "instances": instances}

    props = [
        _prop("surface.register_exists", path,
              f"{path}: a typed register accessor exists", **loc),
        _prop("reset.value", path,
              f"{path}: fresh SimBus holds reset value "
              f"0x{r.reset_value:08X} at every instance address",
              reset_value=r.reset_value, **loc),
    ]
    if r.access.readable:
        props.append(_prop(
            "access.read_value", path,
            f"{path}: read() returns the bus word at the spec address",
            **loc))
    else:
        props.append(_prop(
            "access.read_rejected", path,
            f"{path}: register is {r.access.value}; no read() is exposed",
            **loc))
    if r.access.writable:
        props.append(_prop(
            "access.write_accepted", path,
            f"{path}: write(v) stores v (masked to {r.size} bits) at the "
            f"spec address", size=r.size, **loc))
    else:
        props.append(_prop(
            "access.write_rejected", path,
            f"{path}: register is {r.access.value}; no write() is exposed",
            **loc))

    for f in r.fields:
        props.extend(_field_properties(p, g, r, f, path, loc))
    return props


def _field_properties(p: Peripheral, g: ChannelGroup | None, r: Register,
                      f: Field, reg_path: str, loc: dict) -> list[Property]:
    path = f"{reg_path}.{f.name}"
    has_getter = f.access.readable and r.access.readable
    has_setter = (f.access.writable and r.access.writable
                  and r.access.readable)
    floc = {**loc, "field": f.name,
            "bit_offset": f.bit_offset, "bit_width": f.bit_width,
            "max_value": f.max_value, "mask": f.mask}
    props = [_prop(
        "surface.field_exists", path,
        f"{path}: getter {'present' if has_getter else 'absent'}, "
        f"setter {'present' if has_setter else 'absent'} per spec access "
        f"({f.access.value} field in {r.access.value} register)",
        has_getter=has_getter, has_setter=has_setter, **floc)]
    if has_setter and has_getter:
        props.append(_prop(
            "field.roundtrip", path,
            f"{path}: for all v in [0, {f.max_value}], set(v) then get() "
            f"returns v", **floc))
    if has_setter:
        props.append(_prop(
            "field.width_bound", path,
            f"{path}: set(v) rejects every v in "
            f"[{f.max_value + 1}, 0x{WORD_MAX:X}]", **floc))
        props.append(_prop(
            "field.position", path,
            f"{path}: set(v) changes only bits "
            f"[{f.bit_offset}, {f.bit_offset + f.bit_width}) of the register",
            **floc))
    return props


def _group_properties(p: Peripheral, g: ChannelGroup,
                      rejected_extra: list[int]) -> list[Property]:
    path = f"{p.name}.{g.name}"
    rejected = sorted({g.count, *rejected_extra, -1})
    props = [_prop(
        "channel.count", path,
        f"{path}: exactly {g.count} channels; indices {rejected} rejected",
        peripheral=p.name, group=g.name, count=g.count,
        rejected_indices=rejected)]
    base_addresses = [p.base_address + g.address_offset + i * g.stride
                      for i in range(g.count)]
    props.append(_prop(
        "channel.addressing", path,
        f"{path}: channel i registers sit at base+offset+i*stride "
        f"(stride 0x{g.stride:X})",
        peripheral=p.name, group=g.name,
        base_addresses=base_addresses,
        registers=[{"register": r.name, "address_offset": r.address_offset}
                   for r in g.registers]))
    return props


def _absence_properties(device: Device,
                        changes: list[Change]) -> list[Property]:
    props = []
    for c in changes:
        if isinstance(c, FieldRenamed):
            path = f"{c.path}.{c.old_name}"
            props.append(_prop(
                "surface.field_absent", path,
                f"{path}: old field name no longer reachable "
                f"(renamed to {c.new_name})",
                peripheral=c.peripheral, group=c.group, register=c.register,
                field=c.old_name))
        elif isinstance(c, FieldRemoved):
            path = f"{c.path}"
            props.append(_prop(
                "surface.field_absent", path,
                f"{path}: removed field no longer reachable",
                peripheral=c.peripheral, group=c.group, register=c.register,
                field=c.field))
        elif isinstance(c, RegisterRemoved):
            props.append(_prop(
                "surface.register_absent", c.path,
                f"{c.path}: removed register no longer reachable",
                peripheral=c.peripheral, group=c.group, register=c.register))
    return props


def derive_properties(device: Device,
                      changes: list[Change] | None = None) -> list[Property]:
    """Derive the full property catalogue for `device`.

    `changes` (the changeset that produced this device version) only *adds*
    absence properties and removed-channel-index rejections; everything else
    is a pure function of the model.
    """
    changes = changes or []
    props: list[Property] = []
    for p in device.peripherals:
        for g in p.channel_groups:
            rejected_extra = [
                i for c in changes
                if isinstance(c, ChannelCountChanged)
                and c.peripheral == p.name and c.group == g.name
                for i in range(c.new_count, c.old_count)
            ]
            props.extend(_group_properties(p, g, rejected_extra))
            for r in g.registers:
                props.extend(_register_properties(p, g, r))
        for r in p.registers:
            props.extend(_register_properties(p, None, r))
    props.extend(_absence_properties(device, changes))
    ids = [pr.id for pr in props]
    assert len(ids) == len(set(ids)), "property ids must be unique"
    return props


def localise(prop: Property, changes: list[Change]) -> Change | None:
    """Longest-prefix match of a property's path against change paths: which
    change owns this property (for failure attribution in the repair loop)."""
    best, best_len = None, -1
    for c in changes:
        cp = c.path
        if (prop.path == cp or prop.path.startswith(cp + ".")
                or cp.startswith(prop.path + ".")):
            if len(cp) > best_len:
                best, best_len = c, len(cp)
    return best
