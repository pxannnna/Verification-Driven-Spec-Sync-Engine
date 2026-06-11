"""Changeset-driven transformation of existing generated libraries.

The transformer applies *targeted edits inside marked regions* of the existing
sources — it does not regenerate files wholesale. Everything outside the
regions owned by a change is preserved verbatim (including any hand-added
comments), which is asserted by the Stage E gate.

Change-type -> edit:
  ChannelCountChanged   rewrite the <G>_COUNT constant in the GROUP region
  FieldRenamed          re-derive identifiers from the new name inside the
                        REG region (constant stems, getter/setter names,
                        marker paths, doc/message mentions)
  AccessChanged         drop the WRITE/SETTER (and/or READ/GETTER) regions a
                        capability loss invalidates; update the access note.
                        Capability *gains* fall back to re-projecting the
                        register region from the new model.
  BitfieldResized       rewrite the <F>_BIT_WIDTH / <F>_BIT_OFFSET constants
                        (masks/bounds/validation all derive from them)
  anything else         re-project the owning peripheral file from the model

`inject_fault=<ChangeKind>` deliberately mis-applies that change-type (for
the Stage F demonstration that the verification layer catches and repairs
real transformer bugs):
  ChannelCountChanged / BitfieldResized : change silently skipped
  FieldRenamed                          : setter name left un-renamed
  AccessChanged                         : write() removed but field setters
                                          (wrongly) left in place
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from pathlib import Path

from ..changes import (AccessChanged, BitfieldResized, Change,
                       ChannelCountChanged, FieldRenamed)
from ..codegen import java_gen, python_gen
from ..model import Device
from .. import naming as nm
from . import regions


@dataclass
class Edit:
    file: str
    change_kind: str
    path: str
    action: str

    def to_dict(self) -> dict:
        return self.__dict__.copy()


class _JavaAdapter:
    language = "java"
    cc = "//"

    def __init__(self, lib_dir: Path, device: Device):
        self.device = device
        self.src_root = (Path(lib_dir) / "src" /
                         Path(nm.java_package(device.name).replace(".", "/")))

    def peripheral_file(self, peripheral: str) -> Path:
        return self.src_root / f"{nm.java_peripheral_class(peripheral)}.java"

    def regen_peripheral(self, peripheral: str) -> str:
        p = self.device.peripheral(peripheral)
        return java_gen._peripheral_file(self.device, p)

    def rename_pairs(self, old: str, new: str) -> list[tuple[str, str]]:
        return [(nm.java_getter(old), nm.java_getter(new)),
                (nm.java_setter(old), nm.java_setter(new))]

    def all_files(self) -> list[Path]:
        return sorted(self.src_root.glob("*.java"))


class _PythonAdapter:
    language = "python"
    cc = "#"

    def __init__(self, lib_dir: Path, device: Device):
        self.device = device
        self.src_root = Path(lib_dir) / nm.py_package(device.name)

    def peripheral_file(self, peripheral: str) -> Path:
        return self.src_root / f"{nm.py_peripheral_module(peripheral)}.py"

    def regen_peripheral(self, peripheral: str) -> str:
        p = self.device.peripheral(peripheral)
        return python_gen._peripheral_module(self.device, p)

    def rename_pairs(self, old: str, new: str) -> list[tuple[str, str]]:
        return [(nm.py_getter(old), nm.py_getter(new)),
                (nm.py_setter(old), nm.py_setter(new))]

    def all_files(self) -> list[Path]:
        return sorted(self.src_root.glob("*.py"))


def _adapter(language: str, lib_dir: Path, new_device: Device):
    if language == "java":
        return _JavaAdapter(lib_dir, new_device)
    if language == "python":
        return _PythonAdapter(lib_dir, new_device)
    raise ValueError(language)


def _stem_replace(text: str, old: str, new: str) -> str:
    """OLD_FOO -> NEW_FOO constant stems."""
    return re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}_", f"{new}_", text)


def _word_replace(text: str, old: str, new: str) -> str:
    return re.sub(rf"(?<![A-Za-z0-9_]){re.escape(old)}(?![A-Za-z0-9_])",
                  new, text)


def _replace_count(region: str, group: str, old: int, new: int) -> str:
    pattern = rf"(?<![A-Za-z0-9_]){group}_COUNT = {old}(?![0-9])"
    out, n = re.subn(pattern, f"{group}_COUNT = {new}", region)
    if n != 1:
        raise ValueError(f"expected exactly one {group}_COUNT = {old}, found {n}")
    return out


def _replace_const(region: str, name: str, old: int, new: int) -> str:
    pattern = rf"(?<![A-Za-z0-9_]){name} = {old}(?![0-9])"
    out, n = re.subn(pattern, f"{name} = {new}", region)
    if n != 1:
        raise ValueError(f"expected exactly one {name} = {old}, found {n}")
    return out


def _register_path(c) -> str:
    g = f"{c.group}." if getattr(c, "group", None) else ""
    return f"{c.peripheral}.{g}{c.register}"


def repair_target(change: Change) -> tuple[str, str] | None:
    """(region kind, region path) that re-projecting fixes this change; None
    means the whole peripheral file must be re-projected."""
    if isinstance(change, ChannelCountChanged):
        return ("GROUP", change.path)
    if isinstance(change, BitfieldResized):
        return ("REG", _register_path(change))
    if isinstance(change, (FieldRenamed, AccessChanged)):
        return ("REG", _register_path(change))
    if hasattr(change, "register") and not hasattr(change, "field"):
        reg = change.register
        if isinstance(reg, str):
            return ("REG", _register_path(change))
    return None


def reproject_region(language: str, lib_dir: str | Path, new_device: Device,
                     kind: str, path: str) -> Edit:
    """Replace one region with its from-scratch projection of the new model.
    This is the repair primitive: correct by construction for that region."""
    ad = _adapter(language, Path(lib_dir), new_device)
    peripheral = path.split(".")[0]
    file = ad.peripheral_file(peripheral)
    regen = ad.regen_peripheral(peripheral)
    new_region = regions.get_region(regen, ad.cc, kind, path)
    src = file.read_text()
    file.write_text(regions.replace_region(src, ad.cc, kind, path, new_region))
    return Edit(file=str(file), change_kind="repair", path=path,
                action=f"reprojected region {kind}:{path} from spec")


def reproject_file(language: str, lib_dir: str | Path, new_device: Device,
                   peripheral: str) -> Edit:
    ad = _adapter(language, Path(lib_dir), new_device)
    file = ad.peripheral_file(peripheral)
    file.write_text(ad.regen_peripheral(peripheral))
    return Edit(file=str(file), change_kind="repair", path=peripheral,
                action="reprojected whole peripheral file from spec")


def transform(language: str, lib_dir: str | Path, old_device: Device,
              new_device: Device, changes: list[Change],
              inject_fault: str | None = None) -> list[Edit]:
    """Apply the changeset to an existing generated library in place."""
    lib_dir = Path(lib_dir)
    ad = _adapter(language, lib_dir, new_device)
    edits: list[Edit] = []

    for c in changes:
        faulted = inject_fault == c.kind
        if isinstance(c, ChannelCountChanged):
            if faulted:
                edits.append(Edit(str(ad.peripheral_file(c.peripheral)),
                                  c.kind, c.path,
                                  "FAULT INJECTED: change skipped"))
                continue
            file = ad.peripheral_file(c.peripheral)
            src = regions.edit_region(
                file.read_text(), ad.cc, "GROUP", c.path,
                lambda r: _replace_count(r, c.group, c.old_count, c.new_count))
            file.write_text(src)
            edits.append(Edit(str(file), c.kind, c.path,
                              f"{c.group}_COUNT {c.old_count} -> {c.new_count}"))

        elif isinstance(c, FieldRenamed):
            file = ad.peripheral_file(c.peripheral)
            pairs = [] if faulted else ad.rename_pairs(c.old_name, c.new_name)

            def rename(region: str) -> str:
                for old, new in pairs:
                    region = _word_replace(region, old, new)
                if faulted:
                    # mis-apply: rename only the getter, leave the setter
                    g_old, g_new = ad.rename_pairs(c.old_name, c.new_name)[0]
                    region = _word_replace(region, g_old, g_new)
                region = _stem_replace(region, c.old_name, c.new_name)
                region = _word_replace(region, c.old_name, c.new_name)
                return region

            src = regions.edit_region(file.read_text(), ad.cc, "REG",
                                      _register_path(c), rename)
            file.write_text(src)
            action = (f"FAULT INJECTED: renamed {c.old_name} -> {c.new_name} "
                      f"except setter" if faulted else
                      f"renamed {c.old_name} -> {c.new_name} (identifiers, "
                      f"markers, docs)")
            edits.append(Edit(str(file), c.kind, c.path, action))

        elif isinstance(c, AccessChanged):
            file = ad.peripheral_file(c.peripheral)
            rpath = _register_path(c)
            src = file.read_text()
            gained_read = c.new_access.readable and not c.old_access.readable
            gained_write = c.new_access.writable and not c.old_access.writable
            if gained_read or gained_write:
                regen = ad.regen_peripheral(c.peripheral)
                new_region = regions.get_region(regen, ad.cc, "REG", rpath)
                src = regions.replace_region(src, ad.cc, "REG", rpath,
                                             new_region)
                action = "capability gained: register region reprojected"
            else:
                old_reg = (old_device.peripheral(c.peripheral)
                           .channel_group(c.group).register(c.register)
                           if c.group else
                           old_device.peripheral(c.peripheral)
                           .register(c.register))
                if c.old_access.writable and not c.new_access.writable:
                    if not faulted:
                        # (fault mode leaves write() in place — a partial
                        # transform that still compiles, so the violation is
                        # caught by the property suite, not the compiler)
                        src = regions.remove_region(src, ad.cc, "WRITE", rpath)
                    for f in old_reg.fields:
                        fp = f"{rpath}.{f.name}"
                        if regions.has_region(src, ad.cc, "SETTER", fp):
                            src = regions.remove_region(src, ad.cc,
                                                        "SETTER", fp)
                if c.old_access.readable and not c.new_access.readable:
                    for kind in ("READ", "GETTER", "SETTER"):
                        for f in old_reg.fields:
                            fp = f"{rpath}.{f.name}"
                            if regions.has_region(src, ad.cc, kind, fp):
                                src = regions.remove_region(src, ad.cc, kind, fp)
                        if regions.has_region(src, ad.cc, kind, rpath):
                            src = regions.remove_region(src, ad.cc, kind, rpath)
                src = regions.edit_region(
                    src, ad.cc, "REG", rpath,
                    lambda r: r.replace(f"Access: {c.old_access.value}",
                                        f"Access: {c.new_access.value}"))
                action = (f"FAULT INJECTED: setters removed but write() left"
                          if faulted else
                          f"access {c.old_access.value} -> "
                          f"{c.new_access.value}: invalidated accessors removed")
            file.write_text(src)
            edits.append(Edit(str(file), c.kind, c.path, action))

        elif isinstance(c, BitfieldResized):
            if faulted:
                edits.append(Edit(str(ad.peripheral_file(c.peripheral)),
                                  c.kind, c.path,
                                  "FAULT INJECTED: change skipped"))
                continue
            file = ad.peripheral_file(c.peripheral)
            fpath = f"{_register_path(c)}.{c.field}"

            def resize(region: str) -> str:
                region = _replace_const(region, f"{c.field}_BIT_WIDTH",
                                        c.old_width, c.new_width)
                if c.old_offset != c.new_offset:
                    region = _replace_const(region, f"{c.field}_BIT_OFFSET",
                                            c.old_offset, c.new_offset)
                return region

            src = regions.edit_region(file.read_text(), ad.cc, "FIELD",
                                      fpath, resize)
            file.write_text(src)
            edits.append(Edit(str(file), c.kind, c.path,
                              f"width {c.old_width} -> {c.new_width}"))

        else:
            # No targeted edit implemented: re-project the owning peripheral.
            edits.append(reproject_file(language, lib_dir, new_device,
                                        c.peripheral))
            edits[-1].change_kind = c.kind
            edits[-1].path = c.path

    _update_headers(ad, new_device)
    return edits


def _update_headers(ad, new_device: Device) -> None:
    pattern = re.compile(r"(GENERATED by specsync from spec )\S+ v\S+")
    repl = rf"\g<1>{new_device.name} v{new_device.version}"
    for f in ad.all_files():
        src = f.read_text()
        new_src = pattern.sub(repl, src, count=1)
        if new_src != src:
            f.write_text(new_src)
