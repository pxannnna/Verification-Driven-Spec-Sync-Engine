"""Canonical register-map model.

Language-agnostic, normalised representation of a device spec:
peripherals -> (registers | channel groups) -> registers -> fields.
All SVD inheritance (access, size, reset value) is resolved at parse time,
so every node here carries its *effective* attributes.
"""
from __future__ import annotations

from dataclasses import dataclass, field as dc_field
from enum import Enum


class Access(Enum):
    RW = "read-write"
    RO = "read-only"
    WO = "write-only"

    @property
    def readable(self) -> bool:
        return self in (Access.RW, Access.RO)

    @property
    def writable(self) -> bool:
        return self in (Access.RW, Access.WO)


@dataclass(frozen=True)
class Field:
    name: str
    bit_offset: int
    bit_width: int
    access: Access
    description: str = ""

    @property
    def max_value(self) -> int:
        return (1 << self.bit_width) - 1

    @property
    def mask(self) -> int:
        return self.max_value << self.bit_offset

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "bit_offset": self.bit_offset,
            "bit_width": self.bit_width,
            "access": self.access.value,
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: dict) -> "Field":
        return Field(d["name"], d["bit_offset"], d["bit_width"],
                     Access(d["access"]), d.get("description", ""))


@dataclass(frozen=True)
class Register:
    name: str
    address_offset: int  # relative to peripheral base (or channel block base)
    size: int            # bits
    access: Access
    reset_value: int
    fields: tuple[Field, ...] = ()
    description: str = ""

    def field(self, name: str) -> Field:
        for f in self.fields:
            if f.name == name:
                return f
        raise KeyError(name)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "address_offset": self.address_offset,
            "size": self.size,
            "access": self.access.value,
            "reset_value": self.reset_value,
            "fields": [f.to_dict() for f in self.fields],
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: dict) -> "Register":
        return Register(d["name"], d["address_offset"], d["size"],
                        Access(d["access"]), d["reset_value"],
                        tuple(Field.from_dict(f) for f in d["fields"]),
                        d.get("description", ""))


@dataclass(frozen=True)
class ChannelGroup:
    """Normalised from an SVD <cluster> with dim: N identical channel blocks."""
    name: str            # e.g. "CH" (dim placeholder stripped)
    count: int
    address_offset: int  # offset of channel 0 relative to peripheral base
    stride: int          # dimIncrement
    registers: tuple[Register, ...] = ()
    description: str = ""

    def register(self, name: str) -> Register:
        for r in self.registers:
            if r.name == name:
                return r
        raise KeyError(name)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "count": self.count,
            "address_offset": self.address_offset,
            "stride": self.stride,
            "registers": [r.to_dict() for r in self.registers],
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: dict) -> "ChannelGroup":
        return ChannelGroup(d["name"], d["count"], d["address_offset"], d["stride"],
                            tuple(Register.from_dict(r) for r in d["registers"]),
                            d.get("description", ""))


@dataclass(frozen=True)
class Peripheral:
    name: str
    base_address: int
    registers: tuple[Register, ...] = ()
    channel_groups: tuple[ChannelGroup, ...] = ()
    description: str = ""

    def register(self, name: str) -> Register:
        for r in self.registers:
            if r.name == name:
                return r
        raise KeyError(name)

    def channel_group(self, name: str) -> ChannelGroup:
        for g in self.channel_groups:
            if g.name == name:
                return g
        raise KeyError(name)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "base_address": self.base_address,
            "registers": [r.to_dict() for r in self.registers],
            "channel_groups": [g.to_dict() for g in self.channel_groups],
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: dict) -> "Peripheral":
        return Peripheral(d["name"], d["base_address"],
                          tuple(Register.from_dict(r) for r in d["registers"]),
                          tuple(ChannelGroup.from_dict(g) for g in d["channel_groups"]),
                          d.get("description", ""))


@dataclass(frozen=True)
class Device:
    name: str
    version: str
    peripherals: tuple[Peripheral, ...] = ()
    description: str = ""

    def peripheral(self, name: str) -> Peripheral:
        for p in self.peripherals:
            if p.name == name:
                return p
        raise KeyError(name)

    def to_dict(self) -> dict:
        return {
            "name": self.name,
            "version": self.version,
            "peripherals": [p.to_dict() for p in self.peripherals],
            "description": self.description,
        }

    @staticmethod
    def from_dict(d: dict) -> "Device":
        return Device(d["name"], d["version"],
                      tuple(Peripheral.from_dict(p) for p in d["peripherals"]),
                      d.get("description", ""))
