"""
Prodesign-style ref_code: dot segments map to structural depth.

Prefer stored ``hierarchy_level`` when set (and not ``unknown``); otherwise infer from segment count.
"""
from __future__ import annotations

_LEVEL_DISPLAY: dict[str, str] = {
    "section": "Section",
    "preambles": "Preambles",
    "location": "Location",
    "system": "System",
    "cgd": "Component Group Descriptor (CGD)",
    "measured_item": "Measured item",
    "unknown": "Unknown",
}

# Depth → enum when DB column is missing (2..6 fixed; 7+ measured item).
_DEPTH_TO_LEVEL: dict[int, str] = {
    2: "section",
    3: "preambles",
    4: "location",
    5: "system",
    6: "cgd",
}


def ref_segment_depth(ref_code: str | None) -> int | None:
    if ref_code is None:
        return None
    s = str(ref_code).strip()
    if not s:
        return None
    parts = [p for p in s.split(".") if p != ""]
    return len(parts) if parts else None


def effective_hierarchy_level(
    hierarchy_level: str | None,
    ref_code: str | None,
    *,
    ref_depth: int | None = None,
) -> str | None:
    """Return normalized enum string (section|…|measured_item|unknown) or None."""
    hl = (hierarchy_level or "").strip().lower() or None
    depth = ref_depth if ref_depth is not None else ref_segment_depth(ref_code)
    if hl and hl != "unknown" and hl in _LEVEL_DISPLAY:
        return hl
    if depth is not None and depth >= 7:
        return "measured_item"
    if depth is not None and depth in _DEPTH_TO_LEVEL:
        return _DEPTH_TO_LEVEL[depth]
    if hl == "unknown":
        return "unknown"
    return None


def ref_level_label(
    hierarchy_level: str | None,
    ref_code: str | None,
    *,
    ref_depth: int | None = None,
) -> str | None:
    """Human-readable Prodesign level for UI and citations."""
    eff = effective_hierarchy_level(hierarchy_level, ref_code, ref_depth=ref_depth)
    if eff:
        return _LEVEL_DISPLAY.get(eff)
    return None


def citation_hierarchy_fields(
    hierarchy_level: str | None,
    ref_code: str | None,
    *,
    ref_depth: int | None = None,
) -> dict[str, str | int | None]:
    """Fields to merge into citation dicts and API models."""
    depth = ref_depth if ref_depth is not None else ref_segment_depth(ref_code)
    eff = effective_hierarchy_level(hierarchy_level, ref_code, ref_depth=depth)
    label = ref_level_label(hierarchy_level, ref_code, ref_depth=depth)
    return {
        "hierarchy_level": eff,
        "ref_depth": depth,
        "ref_level_label": label,
    }
