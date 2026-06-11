"""Semantic differ: canonical model x canonical model -> typed changeset.

Diffs by name within matching parents. Rename folding: a (removed, added)
field pair within the same register that agrees on (bit_offset, bit_width,
access) is reported as a single FieldRenamed instead of FieldRemoved +
FieldAdded. Field-level access changes are suppressed when they are a pure
consequence of a register-level AccessChanged (the register record subsumes
them).
"""
from __future__ import annotations

from .changes import (AccessChanged, BitfieldResized, Change,
                      ChannelCountChanged, FieldAccessChanged, FieldAdded,
                      FieldRemoved, FieldRenamed, PeripheralAdded,
                      PeripheralRemoved, RegisterAdded, RegisterRemoved,
                      ResetValueChanged)
from .model import Device, Peripheral, Register


def diff_devices(old: Device, new: Device) -> list[Change]:
    changes: list[Change] = []
    old_p = {p.name: p for p in old.peripherals}
    new_p = {p.name: p for p in new.peripherals}
    for name in old_p:
        if name not in new_p:
            changes.append(PeripheralRemoved(peripheral=name))
    for name, p in new_p.items():
        if name not in old_p:
            changes.append(PeripheralAdded(peripheral=name, model=p))
    for name in old_p:
        if name in new_p:
            changes.extend(_diff_peripheral(old_p[name], new_p[name]))
    return changes


def _diff_peripheral(old: Peripheral, new: Peripheral) -> list[Change]:
    changes: list[Change] = []
    changes.extend(_diff_register_set(old.name, None, old.registers, new.registers))
    old_g = {g.name: g for g in old.channel_groups}
    new_g = {g.name: g for g in new.channel_groups}
    for gname, og in old_g.items():
        ng = new_g.get(gname)
        if ng is None:
            # No dedicated record needed for the demo matrix; model group
            # removal as removal of its registers.
            for r in og.registers:
                changes.append(RegisterRemoved(peripheral=old.name,
                                               register=r.name, group=gname))
            continue
        if og.count != ng.count:
            changes.append(ChannelCountChanged(
                peripheral=old.name, group=gname,
                old_count=og.count, new_count=ng.count))
        changes.extend(_diff_register_set(old.name, gname,
                                          og.registers, ng.registers))
    for gname, ng in new_g.items():
        if gname not in old_g:
            for r in ng.registers:
                changes.append(RegisterAdded(peripheral=old.name,
                                             register=r, group=gname))
    return changes


def _diff_register_set(peripheral: str, group: str | None,
                       old_regs, new_regs) -> list[Change]:
    changes: list[Change] = []
    old_r = {r.name: r for r in old_regs}
    new_r = {r.name: r for r in new_regs}
    for name in old_r:
        if name not in new_r:
            changes.append(RegisterRemoved(peripheral=peripheral,
                                           register=name, group=group))
    for name, r in new_r.items():
        if name not in old_r:
            changes.append(RegisterAdded(peripheral=peripheral,
                                         register=r, group=group))
    for name in old_r:
        if name in new_r:
            changes.extend(_diff_register(peripheral, group,
                                          old_r[name], new_r[name]))
    return changes


def _diff_register(peripheral: str, group: str | None,
                   old: Register, new: Register) -> list[Change]:
    changes: list[Change] = []
    register_access_changed = old.access != new.access
    if register_access_changed:
        changes.append(AccessChanged(peripheral=peripheral, register=old.name,
                                     old_access=old.access,
                                     new_access=new.access, group=group))
    if old.reset_value != new.reset_value:
        changes.append(ResetValueChanged(peripheral=peripheral,
                                         register=old.name,
                                         old_value=old.reset_value,
                                         new_value=new.reset_value,
                                         group=group))

    old_f = {f.name: f for f in old.fields}
    new_f = {f.name: f for f in new.fields}
    removed = [f for n, f in old_f.items() if n not in new_f]
    added = [f for n, f in new_f.items() if n not in old_f]

    # Rename folding: exact (offset, width, access) match between one removed
    # and one added field. Conservative: anything ambiguous stays add+remove.
    renames: list[tuple] = []
    for rf in list(removed):
        matches = [af for af in added
                   if (af.bit_offset, af.bit_width, af.access)
                   == (rf.bit_offset, rf.bit_width, rf.access)]
        if len(matches) == 1:
            af = matches[0]
            renames.append((rf, af))
            removed.remove(rf)
            added.remove(af)

    for rf, af in renames:
        changes.append(FieldRenamed(peripheral=peripheral, register=old.name,
                                    old_name=rf.name, new_name=af.name,
                                    group=group))
    for f in removed:
        changes.append(FieldRemoved(peripheral=peripheral, register=old.name,
                                    field=f.name, group=group))
    for f in added:
        changes.append(FieldAdded(peripheral=peripheral, register=old.name,
                                  field=f, group=group))

    for name in old_f:
        if name not in new_f:
            continue
        of, nf = old_f[name], new_f[name]
        if (of.bit_width, of.bit_offset) != (nf.bit_width, nf.bit_offset):
            changes.append(BitfieldResized(
                peripheral=peripheral, register=old.name, field=name,
                old_width=of.bit_width, new_width=nf.bit_width,
                old_offset=of.bit_offset, new_offset=nf.bit_offset,
                group=group))
        if of.access != nf.access and not register_access_changed:
            changes.append(FieldAccessChanged(
                peripheral=peripheral, register=old.name, field=name,
                old_access=of.access, new_access=nf.access, group=group))
    return changes
