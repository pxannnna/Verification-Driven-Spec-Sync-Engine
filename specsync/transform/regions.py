"""Region-marker utilities shared by both transformer backends.

Generated sources delimit every unit the engine may need to touch with
    <cc> region:KIND:PATH ... <cc> endregion:KIND:PATH
where <cc> is the language's line-comment token. (KIND, PATH) pairs are
unique within a file, so a region is an exact, addressable text span.
"""
from __future__ import annotations


class RegionNotFound(KeyError):
    pass


def _find(lines: list[str], cc: str, kind: str, path: str) -> tuple[int, int]:
    start_marker = f"{cc} region:{kind}:{path}"
    end_marker = f"{cc} endregion:{kind}:{path}"
    start = end = None
    for i, line in enumerate(lines):
        s = line.strip()
        if s == start_marker:
            start = i
        elif s == end_marker:
            end = i
            break
    if start is None or end is None or end < start:
        raise RegionNotFound(f"region {kind}:{path} not found")
    return start, end


def get_region(src: str, cc: str, kind: str, path: str) -> str:
    lines = src.splitlines()
    start, end = _find(lines, cc, kind, path)
    return "\n".join(lines[start:end + 1])


def replace_region(src: str, cc: str, kind: str, path: str,
                   new_text: str) -> str:
    lines = src.splitlines()
    start, end = _find(lines, cc, kind, path)
    new_lines = lines[:start] + new_text.splitlines() + lines[end + 1:]
    return "\n".join(new_lines) + ("\n" if src.endswith("\n") else "")


def remove_region(src: str, cc: str, kind: str, path: str) -> str:
    """Remove a region including its markers, collapsing the blank line that
    preceded it so the result reads like it was never generated."""
    lines = src.splitlines()
    start, end = _find(lines, cc, kind, path)
    if start > 0 and lines[start - 1].strip() == "":
        start -= 1
    new_lines = lines[:start] + lines[end + 1:]
    return "\n".join(new_lines) + ("\n" if src.endswith("\n") else "")


def has_region(src: str, cc: str, kind: str, path: str) -> bool:
    try:
        _find(src.splitlines(), cc, kind, path)
        return True
    except RegionNotFound:
        return False


def edit_region(src: str, cc: str, kind: str, path: str, fn) -> str:
    """Apply fn(region_text) -> new_region_text to one region."""
    old = get_region(src, cc, kind, path)
    return replace_region(src, cc, kind, path, fn(old))


def strip_regions(src: str, cc: str, specs: list[tuple[str, str]]) -> str:
    """Remove the listed (kind, path) regions — used by the gate that asserts
    everything *outside* affected regions survived a transform untouched."""
    for kind, path in specs:
        src = remove_region(src, cc, kind, path)
    return src
