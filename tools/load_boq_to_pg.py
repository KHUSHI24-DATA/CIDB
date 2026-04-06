"""
Load Structured BoQ Excel files into PostgreSQL (schema in sql/02_schema.sql).

Usage:
  Set DATABASE_URL in f:\\CIDB\\.env (see .env.example), or export it in the shell.
  python load_boq_to_pg.py --ddl        # print order to run SQL files
  python load_boq_to_pg.py --catalogue  # Prodesign: sections, plumbing+mech CGD, CDG dictionary
  python load_boq_to_pg.py --boq        # load all xlsx under Data/Structured BoQ

Requires: pip install openpyxl psycopg[binary]
"""
from __future__ import annotations

import argparse
import hashlib
import os
import re
from pathlib import Path

import openpyxl
import psycopg

from boq_ref_decode import decode_row, reconcile_priced_flags
from env_bootstrap import load_env

ROOT = Path(__file__).resolve().parents[1]
DATA_BOQ = ROOT / "Data" / "Structured BoQ"
PRODESIGN = DATA_BOQ / "Prodesign Master catalogue R1.xlsx"


def resolve_prodesign_workbook() -> Path:
    """
    Prefer exact R1 filename; otherwise first match Prodesign Master catalogue*.xlsx under Structured BoQ.
    Expected sheets: New list of sections, Plumbing catalogue, Mechanical catalogue, Electrical catalogue, CDG Dictionary.
    """
    if PRODESIGN.is_file():
        return PRODESIGN
    candidates = sorted(DATA_BOQ.glob("Prodesign Master catalogue*.xlsx"))
    if candidates:
        return candidates[0]
    raise FileNotFoundError(
        f"Place the Prodesign workbook in {DATA_BOQ} as {PRODESIGN.name} "
        f"or Prodesign Master catalogue*.xlsx"
    )

# Section code at start of description: "R11 - ...", "R11/R12 - ..."
LEADING_SECTION_RE = re.compile(
    r"^([A-Z]{1,2}\d{2,3})(?:\s*/\s*[A-Z]{1,2}\d{2,3})*\s*[-–—]\s*",
    re.IGNORECASE,
)
# Fallback: first token like R11 in text
FALLBACK_SECTION_RE = re.compile(r"\b([RSCU]\d{2,3})\b", re.IGNORECASE)


def norm_cell(v):
    if v is None:
        return None
    if isinstance(v, float) and v.is_integer():
        return int(v)
    return v


def row_looks_like_header(values: tuple) -> bool:
    if not values:
        return False
    first = values[0]
    if first is None:
        return False
    s = str(first).strip().lower()
    if s not in ("ref", "code"):
        return False
    flat = [str(x).strip().lower() for x in values if x is not None]
    return "unit" in flat and ("qty" in flat or "quantity" in flat)


def build_colmap(header: tuple) -> dict[str, int]:
    idx = {}
    for i, c in enumerate(header):
        if c is None:
            continue
        key = str(c).strip().lower().replace(" ", "_")
        idx[key] = i
    def pick(*names):
        for n in names:
            if n in idx:
                return idx[n]
        return None
    return {
        "ref": pick("ref", "code"),
        "desc": pick("description", "item_description"),
        "unit": pick("unit"),
        "qty": pick("qty", "quantity"),
        "rate": pick("rate"),
        "amount": pick("amount"),
        "level": pick("level", "levels"),
    }


def wbs_depth(ref) -> int | None:
    if ref is None:
        return None
    s = str(ref).strip()
    if not s:
        return None
    return len(s.split("."))


def infer_section_from_description(desc: str | None) -> str | None:
    if not desc:
        return None
    m = LEADING_SECTION_RE.match(desc.strip())
    if m:
        return m.group(1).upper()
    m2 = FALLBACK_SECTION_RE.search(desc)
    if m2:
        return m2.group(1).upper()
    return None


def is_number(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool)


def coerce_numeric(x):
    """Excel BOQ cells: numbers, or text like 'Included' / 'n/a' → None for NUMERIC columns."""
    if x is None:
        return None
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return x
    if isinstance(x, str):
        s = x.strip()
        if not s:
            return None
        sl = s.lower().replace(",", "")
        if sl in (
            "included",
            "include",
            "allow",
            "allowance",
            "n/a",
            "na",
            "-",
            "—",
            "nil",
            "item",
            "lumpsum",
            "lump sum",
            "tba",
            "tbc",
        ):
            return None
        if not any(c.isdigit() for c in s):
            return None
        try:
            v = float(s.replace(",", "").replace(" ", ""))
            if v.is_integer():
                return int(v)
            return v
        except ValueError:
            return None
    return None


def priced_line(qty, amount) -> bool:
    return is_number(amount) and amount != 0


def discipline_from_filename(name: str) -> str | None:
    u = name.upper()
    if " ELEC" in u or "ELECTRICAL" in u:
        return "Electrical"
    if " PH" in u or "PLUMBING" in u:
        return "Plumbing"
    if " MECH" in u or "MECHANICAL" in u:
        return "Mechanical"
    if " LIFT" in u:
        return "Lifts"
    if " GEN" in u:
        return "General"
    if " PV" in u:
        return "PV"
    if " MEDGAS" in u:
        return "Medgas"
    if "CIM MECH" in u:
        return "Mechanical"
    return None


def project_name_from_file(stem: str) -> str:
    return stem.replace("  ", " ").strip()


def connect():
    load_env()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit(
            "Set DATABASE_URL in .env (see .env.example) or the environment, "
            "e.g. postgresql://postgres:pass@localhost:5432/cidb"
        )
    return psycopg.connect(url)


def run_ddl():
    print("Run in order (psql or GUI):")
    for p in sorted((ROOT / "sql").glob("*.sql")):
        print(f"  psql \"$DATABASE_URL\" -f {p.as_posix()}")


def load_section_catalog(cur, path: Path) -> int:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["New list of sections"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        return 0
    hdr = [str(x).strip().lower() if x else "" for x in rows[0]]
    # Discipline, Section code, Section name / title, Scope intent...
    inserted = 0
    for r in rows[1:]:
        if not r or r[0] is None:
            continue
        disc = str(r[0]).strip()
        code = str(r[1]).strip() if len(r) > 1 and r[1] else None
        if not code:
            continue
        name = str(r[2]).strip() if len(r) > 2 and r[2] else None
        scope = str(r[3]).strip() if len(r) > 3 and r[3] else None
        cur.execute(
            """
            INSERT INTO section_catalog (discipline, section_code, section_name, scope_intent)
            VALUES (%s, %s, %s, %s)
            ON CONFLICT (discipline, section_code) DO UPDATE SET
              section_name = EXCLUDED.section_name,
              scope_intent = EXCLUDED.scope_intent
            """,
            (disc, code, name, scope),
        )
        inserted += 1
    return inserted


def _cell_str(row: tuple, index: int) -> str | None:
    if index >= len(row) or row[index] is None:
        return None
    s = str(row[index]).strip()
    return s if s else None


def load_cgd_catalog_sheet(cur, path: Path, sheet_name: str, discipline: str) -> int:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb[sheet_name]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    inserted = 0
    for r in rows[1:]:
        if not r or r[0] is None:
            continue
        section_code = _cell_str(r, 0)
        if not section_code:
            continue
        section_name = _cell_str(r, 1)
        system_name = _cell_str(r, 2)
        if not system_name:
            system_name = section_name
        if not system_name:
            # Divider / note rows in Prodesign (e.g. only col A filled)
            continue
        cur.execute(
            """
            INSERT INTO cgd_catalog (
              discipline, section_code, section_name, system_name,
              cgd_code, cgd_description, applicability_intent, functional_order, explanatory_note
            ) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)
            """,
            (
                discipline,
                section_code,
                section_name,
                system_name,
                _cell_str(r, 3),
                _cell_str(r, 4),
                _cell_str(r, 5),
                int(r[6]) if is_number(r[6]) else None,
                _cell_str(r, 7),
            ),
        )
        inserted += 1
    return inserted


def load_cgd_dictionary(cur, path: Path) -> int:
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    ws = wb["CDG Dictionary"]
    rows = list(ws.iter_rows(values_only=True))
    wb.close()
    if not rows:
        return 0
    title = rows[0][0] if rows[0] else None
    domain = "Plumbing"
    if title and str(title).strip():
        u = str(title).upper()
        if "MECHANICAL" in u:
            domain = "Mechanical"
        elif "ELECTRICAL" in u:
            domain = "Electrical"
        else:
            domain = "Plumbing"
    inserted = 0
    for r in rows[2:]:
        if not r or (r[0] is None and r[1] is None):
            continue
        code = str(r[0]).strip() if r[0] else None
        if not code:
            continue
        cur.execute(
            """
            INSERT INTO cgd_dictionary_rules (domain, cgd_code_raw, cgd_title, rule_type, content)
            VALUES (%s, %s, %s, %s, %s)
            """,
            (
                domain,
                code,
                str(r[1]).strip() if len(r) > 1 and r[1] else "",
                str(r[2]).strip() if len(r) > 2 and r[2] else "",
                str(r[3]).strip() if len(r) > 3 and r[3] else None,
            ),
        )
        inserted += 1
    return inserted


def sync_systems_from_catalog(cur) -> None:
    cur.execute(
        """
        INSERT INTO systems (system_code, system_name, system_group, discipline)
        SELECT section_code, section_name, discipline, discipline
        FROM section_catalog
        ON CONFLICT (system_code) DO UPDATE SET
          system_name = COALESCE(EXCLUDED.system_name, systems.system_name),
          system_group = COALESCE(EXCLUDED.system_group, systems.system_group),
          discipline = COALESCE(EXCLUDED.discipline, systems.discipline)
        """
    )


def ensure_project(cur, name: str, discipline: str | None) -> int:
    cur.execute(
        "SELECT project_id FROM projects WHERE project_name = %s",
        (name,),
    )
    row = cur.fetchone()
    if row:
        return row[0]
    cur.execute(
        """
        INSERT INTO projects (project_name, notes)
        VALUES (%s, %s)
        RETURNING project_id
        """,
        (name, discipline and f"discipline_hint={discipline}" or None),
    )
    return cur.fetchone()[0]


def load_boq_file(cur, path: Path) -> tuple[int, int]:
    stem = path.stem
    if stem.lower().startswith("prodesign"):
        return 0, 0
    project_name = project_name_from_file(stem)
    disc = discipline_from_filename(path.name)
    project_id = ensure_project(cur, project_name, disc)

    raw = path.read_bytes()
    file_hash = hashlib.sha256(raw).hexdigest()

    cur.execute(
        """
        INSERT INTO source_documents (project_id, file_name, discipline, sheet_name, file_sha256)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (project_id, file_name) DO UPDATE SET
          file_sha256 = EXCLUDED.file_sha256,
          discipline = COALESCE(EXCLUDED.discipline, source_documents.discipline)
        RETURNING source_document_id
        """,
        (project_id, path.name, disc, None, file_hash),
    )
    source_document_id = cur.fetchone()[0]

    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    lines = 0
    for sheet_name in wb.sheetnames:
        ws = wb[sheet_name]
        colmap: dict | None = None
        current_section: str | None = None
        current_cgd_heading: str | None = None
        excel_row = 0
        sheet_rows: list[dict] = []
        for row in ws.iter_rows(values_only=True):
            excel_row += 1
            if row_looks_like_header(row):
                colmap = build_colmap(row)
                current_cgd_heading = None
                continue
            if not colmap:
                continue
            ref_i = colmap.get("ref")
            if ref_i is None or ref_i >= len(row):
                continue
            ref = norm_cell(row[ref_i])
            desc_i = colmap.get("desc")
            desc = str(row[desc_i]).strip() if desc_i is not None and desc_i < len(row) and row[desc_i] else None
            if ref is None and not desc:
                has_value = False
                for k in ("unit", "qty", "rate", "amount"):
                    j = colmap.get(k)
                    if j is None or j >= len(row):
                        continue
                    v = row[j]
                    if v is not None and str(v).strip() != "":
                        has_value = True
                        break
                if not has_value:
                    continue
            unit_i, qty_i, rate_i, amt_i = (
                colmap.get("unit"),
                colmap.get("qty"),
                colmap.get("rate"),
                colmap.get("amount"),
            )
            unit = str(row[unit_i]).strip() if unit_i is not None and unit_i < len(row) and row[unit_i] else None
            qty_raw = row[qty_i] if qty_i is not None and qty_i < len(row) else None
            rate_raw = row[rate_i] if rate_i is not None and rate_i < len(row) else None
            amount_raw = row[amt_i] if amt_i is not None and amt_i < len(row) else None
            qty = coerce_numeric(qty_raw)
            rate = coerce_numeric(rate_raw)
            amount = coerce_numeric(amount_raw)
            lvl_i = colmap.get("level")
            level_kind = None
            if lvl_i is not None and lvl_i < len(row) and row[lvl_i] is not None:
                level_kind = str(row[lvl_i]).strip()

            sec = infer_section_from_description(desc)
            if sec:
                current_section = sec

            lk = (level_kind or "").strip().lower()
            if lk == "cgd" and desc:
                current_cgd_heading = desc

            sheet_rows.append(
                {
                    "excel_row": excel_row,
                    "ref": ref,
                    "desc": desc,
                    "unit": unit,
                    "qty": qty,
                    "rate": rate,
                    "amount": amount,
                    "qty_raw": qty_raw,
                    "rate_raw": rate_raw,
                    "amount_raw": amount_raw,
                    "level_kind": level_kind,
                    "current_section": current_section,
                    "current_cgd_heading": current_cgd_heading,
                }
            )

        ref_set: set[str] = set()
        for rec in sheet_rows:
            r = rec["ref"]
            if r is not None and str(r).strip():
                ref_set.add(str(r).strip())

        for rec in sheet_rows:
            ref = rec["ref"]
            desc = rec["desc"]
            unit = rec["unit"]
            qty = rec["qty"]
            rate = rec["rate"]
            amount = rec["amount"]
            qty_raw, rate_raw, amount_raw = rec["qty_raw"], rec["rate_raw"], rec["amount_raw"]
            level_kind = rec["level_kind"]
            excel_row = rec["excel_row"]
            current_section = rec["current_section"]
            current_cgd_heading = rec["current_cgd_heading"]

            dec = decode_row(
                str(ref) if ref is not None else None,
                ref_set,
                excel_level_kind=level_kind,
            )
            is_priced_h = priced_line(qty, amount)
            is_priced, rnote = reconcile_priced_flags(dec, is_priced_h, qty, amount)
            unit_rate_raw = rate if is_priced and rate is not None else None
            total_cost_raw = amount if is_priced and amount is not None else None
            row_fingerprint = hashlib.sha256(
                repr((ref, desc, unit, qty_raw, rate_raw, amount_raw, level_kind)).encode(
                    "utf-8", errors="replace"
                )
            ).hexdigest()

            cur.execute(
                "SELECT system_id FROM systems WHERE system_code = %s",
                (current_section,),
            )
            sys_row = cur.fetchone()
            inferred_system_id = sys_row[0] if sys_row else None

            dn = dec.decode_notes
            if rnote:
                dn = (dn + "; " if dn else "") + rnote

            cur.execute(
                """
                INSERT INTO boq_lines (
                  project_id, source_document_id, sheet_name, excel_row, ref_code, description, unit,
                  quantity, unit_rate, amount, level_kind, is_priced_line,
                  inferred_section_code, inferred_system_id, wbs_depth,
                  wbs_cgd_heading, source_file_row_hash,
                  unit_rate_raw, total_cost_raw,
                  hierarchy_level, parent_ref, section_ref, location_ref, system_ref, cgd_ref,
                  is_structural_row, is_commercial_row, decode_status, decode_notes
                ) VALUES (
                  %s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,
                  %s,%s,%s,%s,%s,%s,%s,%s,%s,%s
                )
                ON CONFLICT (source_document_id, sheet_name, excel_row) DO UPDATE SET
                  project_id = EXCLUDED.project_id,
                  ref_code = EXCLUDED.ref_code,
                  description = EXCLUDED.description,
                  unit = EXCLUDED.unit,
                  quantity = EXCLUDED.quantity,
                  unit_rate = EXCLUDED.unit_rate,
                  amount = EXCLUDED.amount,
                  level_kind = EXCLUDED.level_kind,
                  is_priced_line = EXCLUDED.is_priced_line,
                  inferred_section_code = EXCLUDED.inferred_section_code,
                  inferred_system_id = EXCLUDED.inferred_system_id,
                  wbs_depth = EXCLUDED.wbs_depth,
                  wbs_cgd_heading = EXCLUDED.wbs_cgd_heading,
                  source_file_row_hash = EXCLUDED.source_file_row_hash,
                  unit_rate_raw = EXCLUDED.unit_rate_raw,
                  total_cost_raw = EXCLUDED.total_cost_raw,
                  hierarchy_level = EXCLUDED.hierarchy_level,
                  parent_ref = EXCLUDED.parent_ref,
                  section_ref = EXCLUDED.section_ref,
                  location_ref = EXCLUDED.location_ref,
                  system_ref = EXCLUDED.system_ref,
                  cgd_ref = EXCLUDED.cgd_ref,
                  is_structural_row = EXCLUDED.is_structural_row,
                  is_commercial_row = EXCLUDED.is_commercial_row,
                  decode_status = EXCLUDED.decode_status,
                  decode_notes = EXCLUDED.decode_notes
                """,
                (
                    project_id,
                    source_document_id,
                    sheet_name,
                    excel_row,
                    str(ref) if ref is not None else None,
                    desc,
                    unit,
                    qty,
                    rate,
                    amount,
                    level_kind,
                    is_priced,
                    current_section,
                    inferred_system_id,
                    wbs_depth(ref),
                    current_cgd_heading,
                    row_fingerprint,
                    unit_rate_raw,
                    total_cost_raw,
                    dec.hierarchy_level,
                    dec.parent_ref,
                    dec.section_ref,
                    dec.location_ref,
                    dec.system_ref,
                    dec.cgd_ref,
                    dec.is_structural_row,
                    dec.is_commercial_row,
                    dec.decode_status,
                    dn,
                ),
            )
            lines += 1
    wb.close()
    return source_document_id, lines


def cmd_catalogue():
    try:
        wb_path = resolve_prodesign_workbook()
    except FileNotFoundError as e:
        raise SystemExit(str(e)) from e
    print(f"Using Prodesign workbook: {wb_path.name}")
    with connect() as conn:
        with conn.cursor() as cur:
            cur.execute("TRUNCATE cgd_catalog RESTART IDENTITY")
            cur.execute("TRUNCATE cgd_dictionary_rules RESTART IDENTITY")
            n1 = load_section_catalog(cur, wb_path)
            n2 = load_cgd_catalog_sheet(cur, wb_path, "Plumbing catalogue", "Plumbing")
            n3 = load_cgd_catalog_sheet(cur, wb_path, "Mechanical catalogue", "Mechanical")
            n5 = load_cgd_catalog_sheet(cur, wb_path, "Electrical catalogue", "Electrical")
            n4 = load_cgd_dictionary(cur, wb_path)
            sync_systems_from_catalog(cur)
        conn.commit()
    print(
        f"section_catalog: {n1}, cgd_catalog (P+M+E): {n2 + n3 + n5}, "
        f"cgd_dictionary_rules: {n4}, systems synced."
    )


def cmd_boq():
    if not DATA_BOQ.exists():
        raise SystemExit(f"Missing {DATA_BOQ}")
    files = sorted(DATA_BOQ.glob("*.xlsx"))
    total_lines = 0
    with connect() as conn:
        with conn.cursor() as cur:
            for path in files:
                sid, n = load_boq_file(cur, path)
                if n:
                    print(f"{path.name}: document_id={sid}, lines={n}")
                total_lines += n
            cur.execute("SELECT cidb_refresh_project_system_costs()")
            cur.execute("SELECT cidb_refresh_project_metrics()")
        conn.commit()
    print(f"Total boq_lines touched: {total_lines}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ddl", action="store_true")
    ap.add_argument("--catalogue", action="store_true")
    ap.add_argument("--boq", action="store_true")
    args = ap.parse_args()
    if args.ddl:
        run_ddl()
    elif args.catalogue:
        cmd_catalogue()
    elif args.boq:
        cmd_boq()
    else:
        ap.print_help()


if __name__ == "__main__":
    main()
