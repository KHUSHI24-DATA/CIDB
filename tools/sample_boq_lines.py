"""Print sample BOQ rows that look like priced lines (Qty/Rate/Amount)."""
from pathlib import Path
import openpyxl

def norm_header(c):
    if c is None:
        return ""
    return str(c).strip().lower().replace(" ", "_")

def find_cols(header_row):
    m = {norm_header(c): i for i, c in enumerate(header_row) if c is not None}
    # map flexible names
    def pick(*names):
        for n in names:
            if n in m:
                return m[n]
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

def is_number(x):
    return isinstance(x, (int, float)) and not isinstance(x, bool)

def main():
    root = Path(r"f:\CIDB\Data\Structured BoQ")
    for name in ["Revenue House Plumbing.xlsx", "Motor Museum PH.xlsx"]:
        path = root / name
        wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
        ws = wb[wb.sheetnames[0]]
        rows = list(ws.iter_rows(values_only=True))
        wb.close()
        if not rows:
            continue
        hdr = rows[0]
        ci = find_cols(hdr)
        print(f"\n=== {name} === headers: {hdr}")
        priced = []
        for r in rows[1:]:
            if not r:
                continue
            amt_i, qty_i, rate_i = ci.get("amount"), ci.get("qty"), ci.get("rate")
            amt = r[amt_i] if amt_i is not None and amt_i < len(r) else None
            qty = r[qty_i] if qty_i is not None and qty_i < len(r) else None
            if is_number(amt) and amt != 0:
                priced.append(r)
        print(f"Priced rows (non-zero amount): {len(priced)}")
        for r in priced[:8]:
            print(r)
        # section header rows: ref like 2.1
        print("--- section-like rows (first 15 with Ref/Code and no qty) ---")
        shown = 0
        for r in rows[1:]:
            if shown >= 15:
                break
            ref_i = ci.get("ref")
            if ref_i is None or ref_i >= len(r):
                continue
            qi = ci.get("qty")
            ref, qty = r[ref_i], r[qi] if qi is not None and qi < len(r) else None
            if ref is None:
                continue
            if qty is None or not is_number(qty):
                print(r[:8])
                shown += 1

if __name__ == "__main__":
    main()
