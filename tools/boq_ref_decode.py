"""
Prodesign BoQ Ref decoder: depth -> hierarchy level + ancestor refs (Prodesign / Master catalogue model).

A stored BoQ Ref uses dot-separated segments (each segment is usually a digit 1–9 in practice, but any
non-empty segment is allowed). **Depth** = number of segments after splitting on `.`:

  depth 2 -> Section (e.g. 2.1)
  depth 3 -> Preambles (e.g. 2.1.1)
  depth 4 -> Location
  depth 5 -> System
  depth 6 -> Component Group Descriptor (CGD)
  depth 7+ -> Measured item (priced lines typically here)

Section **codes** like V11 / R12 and titles come from the Master workbook → Postgres `section_catalog`
(sheet *New list of sections*); CGD rows from discipline catalogue sheets → `cgd_catalog`.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Literal

HierarchyLevel = Literal[
    "section",
    "preambles",
    "location",
    "system",
    "cgd",
    "measured_item",
    "unknown",
]


def ref_depth(ref: str | None) -> int | None:
    if ref is None:
        return None
    s = str(ref).strip()
    if not s:
        return None
    parts = [p for p in s.split(".") if p != ""]
    if not parts:
        return None
    return len(parts)


def level_from_depth(depth: int) -> HierarchyLevel:
    if depth <= 0:
        return "unknown"
    if depth == 1:
        return "unknown"
    if depth == 2:
        return "section"
    if depth == 3:
        return "preambles"
    if depth == 4:
        return "location"
    if depth == 5:
        return "system"
    if depth == 6:
        return "cgd"
    return "measured_item"


def parent_ref_string(ref: str | None) -> str | None:
    if not ref:
        return None
    s = str(ref).strip()
    parts = [p for p in s.split(".") if p != ""]
    if len(parts) <= 1:
        return None
    return ".".join(parts[:-1])


def _ancestors(ref: str) -> list[str]:
    parts = [p for p in str(ref).strip().split(".") if p != ""]
    out: list[str] = []
    for i in range(len(parts) - 1, 0, -1):
        out.append(".".join(parts[:i]))
    return out


@dataclass
class DecodeResult:
    hierarchy_level: HierarchyLevel
    parent_ref: str | None
    section_ref: str | None
    location_ref: str | None
    system_ref: str | None
    cgd_ref: str | None
    is_structural_row: bool
    is_commercial_row: bool
    decode_status: str
    decode_notes: str | None


def decode_row(
    ref_code: str | None,
    ref_set: set[str],
    *,
    excel_level_kind: str | None = None,
) -> DecodeResult:
    """
    ref_set: all non-empty ref_code values in the same sheet (for chain validation).
    """
    notes: list[str] = []
    if not ref_code or not str(ref_code).strip():
        return DecodeResult(
            hierarchy_level="unknown",
            parent_ref=None,
            section_ref=None,
            location_ref=None,
            system_ref=None,
            cgd_ref=None,
            is_structural_row=False,
            is_commercial_row=False,
            decode_status="empty_ref",
            decode_notes="Missing ref",
        )

    ref = str(ref_code).strip()
    depth = ref_depth(ref)
    if depth is None:
        return DecodeResult(
            hierarchy_level="unknown",
            parent_ref=None,
            section_ref=None,
            location_ref=None,
            system_ref=None,
            cgd_ref=None,
            is_structural_row=False,
            is_commercial_row=False,
            decode_status="ambiguous_ref",
            decode_notes="Unparseable ref",
        )

    level = level_from_depth(depth)
    parent = parent_ref_string(ref)

    section_ref = location_ref = system_ref = cgd_ref = None
    status = "ok"

    if parent and parent not in ref_set and depth > 2:
        status = "broken_chain"
        notes.append(f"parent_ref {parent} not in sheet")

    for anc in _ancestors(ref):
        if anc not in ref_set:
            continue
        ad = ref_depth(anc)
        if ad == 2:
            section_ref = anc
        elif ad == 4:
            location_ref = anc
        elif ad == 5:
            system_ref = anc
        elif ad == 6:
            cgd_ref = anc

    if depth >= 4 and section_ref is None and status == "ok":
        status = "broken_chain"
        notes.append("no section ancestor in sheet")

    structural = level in ("section", "preambles", "location", "system", "cgd")
    commercial = level == "measured_item"

    lk = (excel_level_kind or "").strip().lower()
    if lk:
        hint_map = {
            "section": "section",
            "preamble": "preambles",
            "preambles": "preambles",
            "location": "location",
            "system": "system",
            "cgd": "cgd",
            "measured": "measured_item",
            "item": "measured_item",
        }
        hinted = hint_map.get(lk)
        if hinted and hinted != level and level != "unknown":
            notes.append(f"excel level_kind={lk} vs ref_depth->{level}")
            status = "level_mismatch"

    return DecodeResult(
        hierarchy_level=level,
        parent_ref=parent,
        section_ref=section_ref,
        location_ref=location_ref,
        system_ref=system_ref,
        cgd_ref=cgd_ref,
        is_structural_row=structural,
        is_commercial_row=commercial,
        decode_status=status,
        decode_notes="; ".join(notes) if notes else None,
    )


def reconcile_priced_flags(
    decode: DecodeResult,
    is_priced_heuristic: bool,
    qty,
    amount,
) -> tuple[bool, str | None]:
    """
    Prefer measured_item + numeric amount for commercial row; keep heuristic as fallback.
    Returns (is_priced_line, optional note).
    """
    note = None
    if decode.hierarchy_level == "measured_item":
        has_amt = amount is not None and str(amount).strip() != "" and amount != 0
        try:
            if amount is not None and float(amount) == 0:
                has_amt = False
        except (TypeError, ValueError):
            pass
        priced = bool(has_amt or is_priced_heuristic)
        if is_priced_heuristic and not has_amt:
            note = "priced_heuristic_without_amount"
        return priced, note
    if is_priced_heuristic and decode.is_structural_row:
        return False, "structural_row_had_amount_flag"
    return is_priced_heuristic, note
