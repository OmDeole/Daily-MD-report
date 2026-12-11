"""
Excel / CSV workbook reader, pre-upload header validator, and `.xlsx` generator.

Converts `.xlsx` / `.xlsm` (via `openpyxl`), `.xls` (via `xlrd`), and `.csv`
into a JSONB-safe dict:
    {
        "SheetNames": ["Sheet1", ...],
        "Sheets": {
            "Sheet1": [[cell00, cell01, ...], ...],
        }
    }
All `date`/`datetime` cells are normalized to `"YYYY-MM-DD"` ISO strings and
non-finite floats (`NaN`, `Inf`) are converted to `None` so PostgreSQL `jsonb`
stores them cleanly.
"""
from __future__ import annotations

import csv
import datetime as dt
import io
import math
import os
import re
from decimal import Decimal
from typing import Any, Dict, List, Optional, Sequence, Tuple

import openpyxl

from .constants import FileSlotSpec

MONTHS_SHORT = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"]


def excel_serial_to_iso(serial: float) -> str:
    """Convert Excel 1900-epoch serial date (20000..90000) to YYYY-MM-DD."""
    try:
        days = int(math.floor(float(serial)))
        if days < 20000 or days > 90000:
            return ""
        # Excel's 1900 leap-year bug treats 1900-02-29 as serial 60 -> base 1899-12-30
        d = dt.date(1899, 12, 30) + dt.timedelta(days=days)
        if d.year >= 2000:
            return d.isoformat()
    except Exception:
        pass
    return ""


def parse_excel_date_to_iso(val: Any) -> str:
    """1:1 port of `parseExcelDateToIso` from `server/engine.ts`."""
    if val is None or val == "" or isinstance(val, bool):
        return ""
    if isinstance(val, dt.datetime):
        return val.date().isoformat()
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, (int, float)):
        if math.isfinite(val) and 20000 < val < 90000:
            iso = excel_serial_to_iso(val)
            if iso:
                return iso
        return ""

    s = str(val).strip()
    if not s:
        return ""

    # ISO YYYY-MM-DD or YYYY/MM/DD
    m_iso = re.match(r"^(\d{4})[-/](\d{1,2})[-/](\d{1,2})", s)
    if m_iso:
        y, mo, da = int(m_iso.group(1)), int(m_iso.group(2)), int(m_iso.group(3))
        if 1 <= mo <= 12 and 1 <= da <= 31:
            return f"{y:04d}-{mo:02d}-{da:02d}"

    # DD-MM-YYYY or DD/MM/YYYY
    m_dmy = re.match(r"^(\d{1,2})[-/](\d{1,2})[-/](\d{4})", s)
    if m_dmy:
        da, mo, y = int(m_dmy.group(1)), int(m_dmy.group(2)), int(m_dmy.group(3))
        if 1 <= mo <= 12 and 1 <= da <= 31:
            return f"{y:04d}-{mo:02d}-{da:02d}"

    # DD-MMM-YYYY or DD-MMM-YY
    m_dmon = re.match(r"^(\d{1,2})[-/\s]([A-Za-z]{3})[-/\s](\d{2,4})", s)
    if m_dmon:
        mon_low = m_dmon.group(2).lower()
        m_idx = next((i for i, m in enumerate(MONTHS_SHORT) if m.lower() == mon_low), -1)
        if m_idx >= 0:
            yr_str = m_dmon.group(3)
            yr = int(f"20{yr_str}") if len(yr_str) == 2 else int(yr_str)
            da = int(m_dmon.group(1))
            return f"{yr:04d}-{m_idx + 1:02d}-{da:02d}"

    # Fallback common timestamp formats
    for fmt in ("%b %d, %Y", "%B %d, %Y", "%m/%d/%Y"):
        try:
            parsed = dt.datetime.strptime(s[:20].strip(), fmt)
            if parsed.year >= 2000:
                return parsed.date().isoformat()
        except ValueError:
            continue
    return ""


def _normalize_cell(val: Any) -> Any:
    """Convert cell value into a PostgreSQL-JSONB-safe primitive."""
    if val is None:
        return None
    if isinstance(val, bool):
        return val
    if isinstance(val, dt.datetime):
        return val.date().isoformat()
    if isinstance(val, dt.date):
        return val.isoformat()
    if isinstance(val, dt.time):
        return val.strftime("%H:%M:%S")
    if isinstance(val, Decimal):
        f = float(val)
        return f if math.isfinite(f) else None
    if isinstance(val, int):
        return val
    if isinstance(val, float):
        if not math.isfinite(val):
            return None
        if val.is_integer():
            return int(val)
        return val
    return str(val)


def _trim_aoa_trailing_blanks(rows: List[List[Any]]) -> List[List[Any]]:
    """Trim trailing completely-empty cells per row and trailing completely-empty rows."""
    cleaned_rows: List[List[Any]] = []
    for row in rows:
        norm_row = [_normalize_cell(c) for c in row]
        while norm_row and (norm_row[-1] is None or str(norm_row[-1]).strip() == ""):
            norm_row.pop()
        cleaned_rows.append(norm_row)
    while cleaned_rows and not cleaned_rows[-1]:
        cleaned_rows.pop()
    return cleaned_rows


def parse_workbook_bytes(raw_bytes: bytes, filename: str) -> Tuple[Dict[str, Any], int]:
    """
    Parse raw `.xlsx` / `.xlsm` / `.xls` / `.csv` bytes into JSONB-ready
    `{"SheetNames": [...], "Sheets": {...}}` and return `(workbook_dict, total_rows)`.
    """
    if not raw_bytes:
        raise ValueError(f"Uploaded file '{filename}' is empty (0 bytes).")

    ext = os.path.splitext(filename or "")[1].lower()
    sheet_names: List[str] = []
    sheets_map: Dict[str, List[List[Any]]] = {}
    total_rows = 0

    if ext == ".csv":
        text = raw_bytes.decode("utf-8-sig", errors="replace")
        reader = csv.reader(io.StringIO(text))
        aoa = _trim_aoa_trailing_blanks([list(r) for r in reader])
        sh_name = os.path.splitext(os.path.basename(filename))[0][:31] or "Sheet1"
        sheet_names.append(sh_name)
        sheets_map[sh_name] = aoa
        total_rows += len(aoa)

    elif ext == ".xls":
        try:
            import xlrd
        except ImportError as exc:
            raise ValueError("xlrd is required to parse legacy .xls files.") from exc
        try:
            book = xlrd.open_workbook(file_contents=raw_bytes)
        except Exception as exc:
            raise ValueError(f"Could not parse .xls workbook '{filename}': {exc}") from exc

        for sh in book.sheets():
            raw_rows: List[List[Any]] = []
            for rx in range(sh.nrows):
                row_vals: List[Any] = []
                for cx in range(sh.ncols):
                    cell = sh.cell(rx, cx)
                    if cell.ctype == xlrd.XL_CELL_EMPTY:
                        row_vals.append(None)
                    elif cell.ctype == xlrd.XL_CELL_DATE:
                        try:
                            dt_tuple = xlrd.xldate_as_tuple(cell.value, book.datemode)
                            row_vals.append(dt.date(dt_tuple[0], dt_tuple[1], dt_tuple[2]).isoformat())
                        except Exception:
                            row_vals.append(cell.value)
                    elif cell.ctype == xlrd.XL_CELL_BOOLEAN:
                        row_vals.append(bool(cell.value))
                    else:
                        row_vals.append(cell.value)
                raw_rows.append(row_vals)
            aoa = _trim_aoa_trailing_blanks(raw_rows)
            sheet_names.append(sh.name)
            sheets_map[sh.name] = aoa
            total_rows += len(aoa)

    else:
        try:
            wb = openpyxl.load_workbook(io.BytesIO(raw_bytes), data_only=True, read_only=True)
        except Exception as exc:
            raise ValueError(f"Invalid or corrupted Excel workbook '{filename}': {exc}") from exc

        try:
            for sh_name in wb.sheetnames:
                ws = wb[sh_name]
                raw_rows = [list(r) for r in ws.iter_rows(values_only=True)]
                aoa = _trim_aoa_trailing_blanks(raw_rows)
                sheet_names.append(sh_name)
                sheets_map[sh_name] = aoa
                total_rows += len(aoa)
        finally:
            wb.close()

    if not sheet_names:
        raise ValueError(f"Workbook '{filename}' contains no sheets.")

    return {"SheetNames": sheet_names, "Sheets": sheets_map}, total_rows


def validate_parsed_workbook_for_slot(
    wb_dict: Dict[str, Any], slot_spec: FileSlotSpec, filename: str
) -> None:
    """
    Pre-flight schema check BEFORE replacing active MinIO/PostgreSQL data so a
    wrong or malformed Excel upload never corrupts the live dashboard.
    """
    sheets = wb_dict.get("Sheets") or {}
    sheet_names = wb_dict.get("SheetNames") or []
    if not sheet_names or all(len(sheets.get(s) or []) == 0 for s in sheet_names):
        raise ValueError(f"Workbook '{filename}' has no data rows in any sheet.")

    # Attendance unit files must have at least one sheet with employee + date headers
    if slot_spec.slot.startswith("manpower_") and slot_spec.slot != "manpower_req":
        found_att_header = False
        for s_name in sheet_names:
            aoa = sheets.get(s_name) or []
            for r_idx in range(min(15, len(aoa))):
                vals = [
                    re.sub(r"\s+", " ", str(v).strip().lower())
                    for v in (aoa[r_idx] or [])
                    if v is not None
                ]
                has_emp = any(
                    kw in x for x in vals for kw in ("emp", "s.no", "sr", "manpower", "name")
                )
                has_dt = any(
                    any(k in x for k in ("202", "dec", "nov", "-26")) or bool(parse_excel_date_to_iso(x))
                    for x in vals
                )
                if has_emp and has_dt:
                    found_att_header = True
                    break
            if found_att_header:
                break
        if not found_att_header:
            raise ValueError(
                f"Attendance file '{filename}' is missing an employee + date header row "
                "(expected columns like 'Emp. No.', 'Employee Name', and date columns)."
            )
        return

    if not slot_spec.required_keywords:
        return

    expected = [kw.lower() for kw in slot_spec.required_keywords]
    min_matches = 1 if len(expected) == 1 else 2

    for s_name in sheet_names:
        aoa = sheets.get(s_name) or []
        for r_idx in range(min(30, len(aoa))):
            vals = [
                re.sub(r"\s+", " ", str(v).strip().lower())
                for v in (aoa[r_idx] or [])
                if v is not None
            ]
            matches = sum(1 for kw in expected if any(kw in rv for rv in vals))
            if matches >= min_matches:
                return

    raise ValueError(
        f"'{filename}' failed column validation for {slot_spec.label}. "
        f"Expected header columns matching: {', '.join(slot_spec.required_keywords)}."
    )


def write_sheets_of_dicts_to_xlsx_bytes(
    sheets: Sequence[Tuple[str, Sequence[Dict[str, Any]], Optional[Sequence[str]]]]
) -> bytes:
    """
    Serialize one or more `(sheet_name, rows_list_of_dicts, optional_header_order)`
    into `.xlsx` bytes in memory (for storing generated workbooks in MinIO).
    """
    wb = openpyxl.Workbook()
    # Remove default blank sheet
    wb.remove(wb.active)

    for sheet_name, rows, explicit_headers in sheets:
        ws = wb.create_sheet(title=sheet_name[:31])
        headers: List[str]
        if explicit_headers is not None:
            headers = list(explicit_headers)
        elif rows:
            seen: List[str] = []
            for r in rows:
                for k in r.keys():
                    if k not in seen:
                        seen.append(k)
            headers = seen
        else:
            headers = []

        if headers:
            ws.append(headers)
        for r in rows:
            ws.append([r.get(h) for h in headers])

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()
