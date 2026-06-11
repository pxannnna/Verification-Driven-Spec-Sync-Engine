"""Typed changeset records.

Each change is a structured record (not a text diff) carrying enough
information to drive (a) code transformation in both backends and (b) oracle /
property generation. `path` gives a stable dotted location into the model;
`kind` is the change-type discriminator used for localisation in the repair
loop and for fault injection.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from typing import Any

from .model import Access, Field, Peripheral, Register


@dataclass(frozen=True)
class Change:
    """Base class. `peripheral` always set; `group` set when the change lives
    inside a channel group rather than directly under the peripheral."""
    peripheral: str

    @property
    def kind(self) -> str:
        return type(self).__name__

    @property
    def path(self) -> str:
        return self.peripheral

    def describe(self) -> str:
        return f"{self.kind} at {self.path}"

    def to_dict(self) -> dict[str, Any]:
        d = {"kind": self.kind, "path": self.path}
        for k, v in self.__dict__.items():
            if isinstance(v, Access):
                v = v.value
            elif isinstance(v, (Register, Field, Peripheral)):
                v = v.to_dict()
            d[k] = v
        return d


@dataclass(frozen=True)
class ChannelCountChanged(Change):
    group: str
    old_count: int
    new_count: int

    @property
    def path(self) -> str:
        return f"{self.peripheral}.{self.group}"

    def describe(self) -> str:
        return (f"ChannelCountChanged at {self.path}: "
                f"{self.old_count} -> {self.new_count} channels")


@dataclass(frozen=True)
class FieldRenamed(Change):
    register: str
    old_name: str
    new_name: str
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}"

    def describe(self) -> str:
        return f"FieldRenamed at {self.path}: {self.old_name} -> {self.new_name}"


@dataclass(frozen=True)
class AccessChanged(Change):
    register: str
    old_access: Access
    new_access: Access
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}"

    def describe(self) -> str:
        return (f"AccessChanged at {self.path}: "
                f"{self.old_access.value} -> {self.new_access.value}")


@dataclass(frozen=True)
class FieldAccessChanged(Change):
    register: str
    field: str
    old_access: Access
    new_access: Access
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}.{self.field}"

    def describe(self) -> str:
        return (f"FieldAccessChanged at {self.path}: "
                f"{self.old_access.value} -> {self.new_access.value}")


@dataclass(frozen=True)
class BitfieldResized(Change):
    register: str
    field: str
    old_width: int
    new_width: int
    old_offset: int
    new_offset: int
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}.{self.field}"

    def describe(self) -> str:
        return (f"BitfieldResized at {self.path}: width "
                f"{self.old_width} -> {self.new_width}")


@dataclass(frozen=True)
class RegisterAdded(Change):
    register: Register
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register.name}"


@dataclass(frozen=True)
class RegisterRemoved(Change):
    register: str
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}"


@dataclass(frozen=True)
class FieldAdded(Change):
    register: str
    field: Field
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}.{self.field.name}"


@dataclass(frozen=True)
class FieldRemoved(Change):
    register: str
    field: str
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}.{self.field}"


@dataclass(frozen=True)
class PeripheralAdded(Change):
    model: Peripheral


@dataclass(frozen=True)
class PeripheralRemoved(Change):
    pass


@dataclass(frozen=True)
class ResetValueChanged(Change):
    register: str
    old_value: int
    new_value: int
    group: str | None = None

    @property
    def path(self) -> str:
        g = f"{self.group}." if self.group else ""
        return f"{self.peripheral}.{g}{self.register}"
