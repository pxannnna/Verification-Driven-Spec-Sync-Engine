"""Stage B gate: diff(v1, v2) is exactly the four expected typed changes;
diff(v1, v1) and diff(v2, v2) are empty (idempotence)."""
import dataclasses

import pytest

from specsync.changes import (AccessChanged, BitfieldResized,
                              ChannelCountChanged, FieldRenamed)
from specsync.differ import diff_devices
from specsync.model import Access
from specsync.svd_parser import parse_svd

from conftest import SPECS


@pytest.fixture(scope="module")
def v1():
    return parse_svd(SPECS / "device_v1.svd")


@pytest.fixture(scope="module")
def v2():
    return parse_svd(SPECS / "device_v2.svd")


def test_diff_is_idempotent(v1, v2):
    assert diff_devices(v1, v1) == []
    assert diff_devices(v2, v2) == []


def test_diff_v1_v2_exact_changeset(v1, v2):
    changes = diff_devices(v1, v2)
    expected = {
        ChannelCountChanged(peripheral="AUDIO", group="CH",
                            old_count=4, new_count=2),
        FieldRenamed(peripheral="SENS", register="CFG",
                     old_name="RANGE", new_name="SCALE"),
        AccessChanged(peripheral="SENS", register="CALIB",
                      old_access=Access.RW, new_access=Access.RO),
        BitfieldResized(peripheral="CLK", register="CR", field="DIV",
                        old_width=4, new_width=6, old_offset=2, new_offset=2),
    }
    assert set(changes) == expected
    assert len(changes) == 4


def test_change_paths_and_serialisation(v1, v2):
    by_kind = {c.kind: c for c in diff_devices(v1, v2)}
    assert by_kind["ChannelCountChanged"].path == "AUDIO.CH"
    assert by_kind["FieldRenamed"].path == "SENS.CFG"
    assert by_kind["AccessChanged"].path == "SENS.CALIB"
    assert by_kind["BitfieldResized"].path == "CLK.CR.DIV"
    for c in by_kind.values():
        d = c.to_dict()
        assert d["kind"] == c.kind and d["path"] == c.path


def test_reverse_diff_detects_inverse_changes(v1, v2):
    """v2 -> v1 must produce the four inverse records (sanity that detection
    is symmetric, not keyed to a fixed direction)."""
    changes = {c.kind: c for c in diff_devices(v2, v1)}
    assert changes["ChannelCountChanged"].new_count == 4
    assert changes["FieldRenamed"].new_name == "RANGE"
    assert changes["AccessChanged"].new_access == Access.RW
    assert changes["BitfieldResized"].new_width == 4
    assert len(changes) == 4
