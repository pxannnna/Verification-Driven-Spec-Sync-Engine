"""CMSIS-SVD parser + normaliser.

Parses the subset of SVD this project uses (peripherals, dim'd clusters,
registers, fields with bitOffset/bitWidth) into the canonical model.
Normalisation performed here so downstream stages never deal with SVD quirks:

- access / size / resetValue inheritance (device -> peripheral -> register;
  register access -> field access),
- <cluster dim=N> becomes a ChannelGroup with the dim placeholder ("[%s]",
  "%s") stripped from the name,
- all numerics (hex "0x..", decimal) parsed to int.
"""
from __future__ import annotations

import re
import xml.etree.ElementTree as ET
from pathlib import Path

from .model import Access, ChannelGroup, Device, Field, Peripheral, Register

_DIM_PLACEHOLDER = re.compile(r"\[?%s\]?")


def _text(elem: ET.Element, tag: str, default: str | None = None) -> str | None:
    child = elem.find(tag)
    if child is None or child.text is None:
        return default
    return child.text.strip()


def _int(elem: ET.Element, tag: str, default: int | None = None) -> int | None:
    raw = _text(elem, tag)
    if raw is None:
        return default
    return int(raw, 0)


def _access(elem: ET.Element, default: Access) -> Access:
    raw = _text(elem, "access")
    return Access(raw) if raw is not None else default


def _parse_field(elem: ET.Element, reg_access: Access) -> Field:
    return Field(
        name=_text(elem, "name"),
        bit_offset=_int(elem, "bitOffset"),
        bit_width=_int(elem, "bitWidth"),
        access=_access(elem, reg_access),
        description=_text(elem, "description", ""),
    )


def _parse_register(elem: ET.Element, default_access: Access,
                    default_size: int, default_reset: int) -> Register:
    access = _access(elem, default_access)
    fields_elem = elem.find("fields")
    fields = tuple(
        _parse_field(f, access) for f in fields_elem.findall("field")
    ) if fields_elem is not None else ()
    return Register(
        name=_text(elem, "name"),
        address_offset=_int(elem, "addressOffset"),
        size=_int(elem, "size", default_size),
        access=access,
        reset_value=_int(elem, "resetValue", default_reset),
        fields=fields,
        description=_text(elem, "description", ""),
    )


def _parse_cluster(elem: ET.Element, default_access: Access,
                   default_size: int, default_reset: int) -> ChannelGroup:
    dim = _int(elem, "dim")
    if dim is None:
        raise ValueError("only dim'd clusters (channel groups) are supported")
    return ChannelGroup(
        name=_DIM_PLACEHOLDER.sub("", _text(elem, "name")),
        count=dim,
        address_offset=_int(elem, "addressOffset"),
        stride=_int(elem, "dimIncrement"),
        registers=tuple(
            _parse_register(r, default_access, default_size, default_reset)
            for r in elem.findall("register")
        ),
        description=_text(elem, "description", ""),
    )


def _parse_peripheral(elem: ET.Element, default_access: Access,
                      default_size: int, default_reset: int) -> Peripheral:
    access = _access(elem, default_access)
    size = _int(elem, "size", default_size)
    reset = _int(elem, "resetValue", default_reset)
    regs_elem = elem.find("registers")
    registers, groups = [], []
    if regs_elem is not None:
        for child in regs_elem:
            if child.tag == "register":
                registers.append(_parse_register(child, access, size, reset))
            elif child.tag == "cluster":
                groups.append(_parse_cluster(child, access, size, reset))
    return Peripheral(
        name=_text(elem, "name"),
        base_address=_int(elem, "baseAddress"),
        registers=tuple(registers),
        channel_groups=tuple(groups),
        description=_text(elem, "description", ""),
    )


def parse_svd(path: str | Path) -> Device:
    root = ET.parse(str(path)).getroot()
    if root.tag != "device":
        raise ValueError(f"not an SVD device file: root tag {root.tag!r}")
    default_access = _access(root, Access.RW)
    default_size = _int(root, "size", 32)
    default_reset = _int(root, "resetValue", 0)
    peripherals = tuple(
        _parse_peripheral(p, default_access, default_size, default_reset)
        for p in root.find("peripherals").findall("peripheral")
    )
    return Device(
        name=_text(root, "name"),
        version=_text(root, "version", ""),
        peripherals=peripherals,
        description=_text(root, "description", ""),
    )
