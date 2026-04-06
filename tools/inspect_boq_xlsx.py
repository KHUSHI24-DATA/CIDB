"""Inspect Structured BoQ Excel files: sheets, headers, row counts."""
from pathlib import Path
import openpyxl
import sys

def inspect(path: Path, max_rows_sample: int = 3):
    wb = openpyxl.load_workbook(path, read_only=True, data_only=True)
    print(f"\n=== {path.name} ===")
    for sn in wb.sheetnames:
        ws = wb[sn]
        rows = ws.iter_rows(min_row=1, max_row=min(5, ws.max_row or 1), values_only=True)
        head = list(rows)
        print(f"  Sheet: {sn!r}  max_row={ws.max_row} max_col={ws.max_column}")
        for i, r in enumerate(head):
            rlist = list(r) if r else []
            preview = rlist[:25]
            more = len(rlist) > 25
            print(f"    row{i+1}: {preview}{'...' if more else ''}")
    wb.close()

def main():
    root = Path(r"f:\CIDB\Data\Structured BoQ")
    samples = [
        "Revenue House Plumbing.xlsx",
        "Motor Museum PH.xlsx",
        "VV191 PH .xlsx",
        "WELLKIN PH.xlsx",
        "WELLKIN MECH.xlsx",
        "Prodesign Master catalogue R1.xlsx",
    ]
    for name in samples:
        p = root / name
        if p.exists():
            inspect(p)
        else:
            print(f"Missing: {name}")

if __name__ == "__main__":
    main()
