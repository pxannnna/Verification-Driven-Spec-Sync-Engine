"""Stage A gate: SVD parsing captures every register/field/access flag,
and the canonical model round-trips through its dict form."""
import pytest

from specsync.model import Access, Device
from specsync.svd_parser import parse_svd

from conftest import SPECS


@pytest.fixture(scope="module")
def v1():
    return parse_svd(SPECS / "device_v1.svd")


@pytest.fixture(scope="module")
def v2():
    return parse_svd(SPECS / "device_v2.svd")


def _reg(d, name, offset, size, access, reset, n_fields, desc=None):
    assert d.name == name
    assert d.address_offset == offset
    assert d.size == size
    assert d.access == access
    assert d.reset_value == reset
    assert len(d.fields) == n_fields


def _field(f, name, offset, width, access):
    assert f.name == name
    assert f.bit_offset == offset
    assert f.bit_width == width
    assert f.access == access


def test_v1_device_header(v1):
    assert v1.name == "AURA"
    assert v1.version == "1.0"
    assert [p.name for p in v1.peripherals] == ["AUDIO", "SENS", "CLK", "SYSCTL"]


def test_v1_audio(v1):
    audio = v1.peripheral("AUDIO")
    assert audio.base_address == 0x4000_0000
    assert len(audio.channel_groups) == 1
    ch = audio.channel_group("CH")
    assert (ch.count, ch.address_offset, ch.stride) == (4, 0x0, 0x10)
    assert [r.name for r in ch.registers] == ["CTRL", "LEVEL"]
    ctrl = ch.register("CTRL")
    _reg(ctrl, "CTRL", 0x0, 32, Access.RW, 0x0, 3)
    _field(ctrl.field("EN"), "EN", 0, 1, Access.RW)
    _field(ctrl.field("GAIN"), "GAIN", 1, 4, Access.RW)
    _field(ctrl.field("MUTE"), "MUTE", 5, 1, Access.RW)
    _reg(ch.register("LEVEL"), "LEVEL", 0x4, 32, Access.RO, 0x0, 0)
    assert [r.name for r in audio.registers] == ["MASTER"]
    master = audio.register("MASTER")
    _reg(master, "MASTER", 0x40, 32, Access.RW, 0x80, 1)
    _field(master.field("VOL"), "VOL", 0, 8, Access.RW)


def test_v1_sens(v1):
    sens = v1.peripheral("SENS")
    assert sens.base_address == 0x4001_0000
    assert sens.channel_groups == ()
    assert [r.name for r in sens.registers] == ["CFG", "DATA", "CALIB"]
    cfg = sens.register("CFG")
    _reg(cfg, "CFG", 0x0, 32, Access.RW, 0x1, 2)
    _field(cfg.field("MODE"), "MODE", 0, 3, Access.RW)
    _field(cfg.field("RANGE"), "RANGE", 3, 2, Access.RW)
    _reg(sens.register("DATA"), "DATA", 0x4, 32, Access.RO, 0x0, 0)
    calib = sens.register("CALIB")
    _reg(calib, "CALIB", 0x8, 32, Access.RW, 0x0, 1)
    _field(calib.field("OFFSET"), "OFFSET", 0, 8, Access.RW)


def test_v1_clk(v1):
    clk = v1.peripheral("CLK")
    assert clk.base_address == 0x4002_0000
    cr = clk.register("CR")
    _reg(cr, "CR", 0x0, 32, Access.RW, 0x0, 2)
    _field(cr.field("SRC"), "SRC", 0, 2, Access.RW)
    _field(cr.field("DIV"), "DIV", 2, 4, Access.RW)
    _reg(clk.register("SR"), "SR", 0x4, 32, Access.RO, 0x1, 0)


def test_v1_sysctl(v1):
    sysctl = v1.peripheral("SYSCTL")
    assert sysctl.base_address == 0x4003_0000
    _reg(sysctl.register("ID"), "ID", 0x0, 32, Access.RO, 0xA100, 0)
    _reg(sysctl.register("RESET"), "RESET", 0x4, 32, Access.WO, 0x0, 0)
    _reg(sysctl.register("STATUS"), "STATUS", 0x8, 32, Access.RO, 0x0, 0)


def test_v2_carries_exactly_the_four_changes(v1, v2):
    assert v2.version == "2.0"
    # 1. ChannelCountChanged: AUDIO.CH 4 -> 2 (stride/offset/registers unchanged)
    ch1, ch2 = v1.peripheral("AUDIO").channel_group("CH"), v2.peripheral("AUDIO").channel_group("CH")
    assert ch2.count == 2
    assert (ch2.address_offset, ch2.stride) == (ch1.address_offset, ch1.stride)
    assert [r.to_dict() for r in ch2.registers] == [r.to_dict() for r in ch1.registers]
    # 2. FieldRenamed: SENS.CFG.RANGE -> SCALE, same placement
    cfg2 = v2.peripheral("SENS").register("CFG")
    assert [f.name for f in cfg2.fields] == ["MODE", "SCALE"]
    _field(cfg2.field("SCALE"), "SCALE", 3, 2, Access.RW)
    # 3. AccessChanged: SENS.CALIB RW -> RO (field inherits RO)
    calib2 = v2.peripheral("SENS").register("CALIB")
    assert calib2.access == Access.RO
    assert calib2.field("OFFSET").access == Access.RO
    # 4. BitfieldResized: CLK.CR.DIV width 4 -> 6
    _field(v2.peripheral("CLK").register("CR").field("DIV"), "DIV", 2, 6, Access.RW)
    # ...and nothing else differs: normalising the four changes away makes the
    # peripheral trees identical.
    d1 = v1.to_dict()
    d2 = v2.to_dict()
    d1["peripherals"][0]["channel_groups"][0]["count"] = 2
    d1["peripherals"][1]["registers"][0]["fields"][1]["name"] = "SCALE"
    d1["peripherals"][1]["registers"][2]["access"] = "read-only"
    d1["peripherals"][1]["registers"][2]["fields"][0]["access"] = "read-only"
    d1["peripherals"][2]["registers"][0]["fields"][1]["bit_width"] = 6
    assert d1["peripherals"] == d2["peripherals"]


def test_roundtrip_through_dict(v1, v2):
    for dev in (v1, v2):
        assert Device.from_dict(dev.to_dict()) == dev
