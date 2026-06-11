"""Shared naming conventions for both backends.

Canonical spec names (e.g. register "CTRL", field "GAIN") map mechanically to
language identifiers. Both the generators and the transformers use these, so a
rename transform is exactly "re-derive the identifiers from the new name".
"""
from __future__ import annotations


def camel(name: str) -> str:
    """SPEC_NAME -> SpecName (single words: CTRL -> Ctrl)."""
    return "".join(part.capitalize() for part in name.lower().split("_"))


def lower_ident(name: str) -> str:
    """SPEC_NAME -> spec_name / ctrl."""
    return name.lower()


# --- Java -----------------------------------------------------------------

def java_package(device_name: str) -> str:
    return f"com.{device_name.lower()}.device"


def java_device_class(device_name: str) -> str:
    return camel(device_name)


def java_peripheral_class(peripheral_name: str) -> str:
    return f"{camel(peripheral_name)}Peripheral"


def java_register_class(register_name: str) -> str:
    return f"{camel(register_name)}Reg"


def java_register_member(register_name: str) -> str:
    return lower_ident(register_name)


def java_group_class(group_name: str) -> str:
    return f"{camel(group_name)}Block"


def java_group_accessor(group_name: str) -> str:
    return lower_ident(group_name)


def java_peripheral_member(peripheral_name: str) -> str:
    return lower_ident(peripheral_name)


def java_getter(field_name: str) -> str:
    return f"get{camel(field_name)}"


def java_setter(field_name: str) -> str:
    return f"set{camel(field_name)}"


# --- Python ---------------------------------------------------------------

def py_package(device_name: str) -> str:
    return device_name.lower()


def py_device_class(device_name: str) -> str:
    return camel(device_name)


def py_peripheral_class(peripheral_name: str) -> str:
    return f"{camel(peripheral_name)}Peripheral"


def py_peripheral_module(peripheral_name: str) -> str:
    return lower_ident(peripheral_name)


def py_register_class(register_name: str) -> str:
    return f"{camel(register_name)}Reg"


def py_register_member(register_name: str) -> str:
    return lower_ident(register_name)


def py_group_class(group_name: str) -> str:
    return f"{camel(group_name)}Block"


def py_group_accessor(group_name: str) -> str:
    return lower_ident(group_name)


def py_peripheral_member(peripheral_name: str) -> str:
    return lower_ident(peripheral_name)


def py_getter(field_name: str) -> str:
    return f"get_{lower_ident(field_name)}"


def py_setter(field_name: str) -> str:
    return f"set_{lower_ident(field_name)}"
