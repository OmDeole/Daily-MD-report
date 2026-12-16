"""
1:1 Python port of `server/engine.ts` (including commit 7056945 updates).

Operates completely in-memory on parsed workbook structures (`{"SheetNames": [...], "Sheets": {...}}`)
loaded from PostgreSQL `ParsedWorkbookData`, with zero dependency on local disk state.
"""
from __future__ import annotations

import datetime as dt
import math
import re
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .constants import (
    get_plant_today_iso,
    mf_matches,
    normalize_mf_scope,
    shift_matches,
)
from .excel_io import (
    MONTHS_SHORT,
    parse_excel_date_to_iso,
    write_sheets_of_dicts_to_xlsx_bytes,
)

WEEKDAYS_SHORT = ["Sun", "Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]

INVALID_MF_NAMES = {
    "",
    "NAN",
    "NONE",
    "NULL",
    "UNMAPPED",
    "UNMAPPED MF",
    "UNASSIGNED",
    "YES",
    "NO",
    "TRUE",
    "FALSE",
    "0",
    "1",
    "-",
    "TOTAL",
    "SUBTOTAL",
}


class MissingRequiredInputError(ValueError):
    """Raised when one of the 4 core required workbooks has not been uploaded yet."""


@dataclass
class WorkbookBundle:
    """All active parsed workbooks loaded from PostgreSQL `ParsedWorkbookData`."""

    singletons: Dict[str, Dict[str, Any]] = field(default_factory=dict)
    # List of (unit_folder_label, filename, workbook_dict) across MF1, MF2, MF3, Machining
    attendance_files: List[Tuple[str, str, Dict[str, Any]]] = field(default_factory=list)


def num_round(val: float, digits: int = 2) -> Any:
    """Match JS `Number(val.toFixed(digits))` cleanly for JSON serialization."""
    if not math.isfinite(val):
        return 0
    factor = 10 ** digits
    rounded = math.floor(val * factor + 0.5) / factor if val >= 0 else -math.floor((-val) * factor + 0.5) / factor
    if rounded == 0:
        return 0
    if float(rounded).is_integer():
        return int(rounded)
    return round(rounded, digits)


def is_valid_mf(mf_val: Any) -> bool:
    if mf_val is None:
        return False
    s = str(mf_val).strip()
    if not s or s.upper() in INVALID_MF_NAMES:
        return False
    return True


def normalize_mf_short(mf_name: Any) -> str:
    s = str(mf_name or "").strip()
    up = s.upper()
    if up in ("MF1", "M1", "MINI FACTORY 1"):
        return "M1"
    if up in ("MF2", "M2", "MINI FACTORY 2"):
        return "M2"
    if up in ("MF3", "M3", "MINI FACTORY 3"):
        return "M3"
    if "MACHINING" in up or up == "M/C":
        return "M/C"
    return s


def find_col(
    headers: Sequence[str],
    candidates: Sequence[str],
    required: bool = False,
    file_label: str = "",
) -> Optional[str]:
    norm_map: Dict[str, str] = {}
    for h in headers:
        key = re.sub(r"\s+", " ", str(h)).strip().lower()
        norm_map[key] = h
    for cand in candidates:
        key = re.sub(r"\s+", " ", cand).strip().lower()
        if key in norm_map:
            return norm_map[key]
    for cand in candidates:
        key = re.sub(r"\s+", " ", cand).strip().lower()
        for norm_col, orig_col in norm_map.items():
            if key in norm_col:
                return orig_col
    if required:
        raise ValueError(
            f"Missing column {list(candidates)} in {file_label}. Actual columns: {list(headers)}"
        )
    return None


def clean_part_no(val: Any) -> str:
    if val is None or isinstance(val, bool):
        return ""
    s = str(val).strip().replace("\n", " ")
    if s.endswith(".0") and s.find(".") == len(s) - 2:
        s = s[:-2]
    s = re.sub(r"^0+(?=[1-9])", "", s)
    if s.lower() in {
        "nan",
        "none",
        "nat",
        "",
        "part no.",
        "part no",
        "total",
        "sub total",
        "subtotal",
        "product number",
        "yes",
        "no",
    }:
        return ""
    return s


def to_float(val: Any) -> float:
    if val is None or val == "" or isinstance(val, bool):
        return 0.0
    if isinstance(val, (int, float)):
        return float(val) if math.isfinite(val) else 0.0
    s = str(val).replace(",", "").replace("%", "").strip()
    if not s:
        return 0.0
    try:
        n = float(s)
        return n if math.isfinite(n) else 0.0
    except ValueError:
        return 0.0


def clean_str(val: Any) -> str:
    if val is None or isinstance(val, bool):
        return ""
    s = str(val).strip()
    if s.lower() in {"nan", "none", "nat"}:
        return ""
    return s


def format_iso_to_display(iso: str) -> str:
    if not iso or len(iso) < 10:
        return iso
    parts = iso[:10].split("-")
    y, m, d = int(parts[0]), int(parts[1]), int(parts[2])
    mon = MONTHS_SHORT[m - 1] if 1 <= m <= 12 else "Dec"
    return f"{d:02d}-{mon}-{y}"


def format_iso_to_short(iso: str, pad_day: bool = True) -> str:
    if not iso or len(iso) < 10:
        return iso
    parts = iso[:10].split("-")
    m, d = int(parts[1]), int(parts[2])
    d_str = f"{d:02d}" if pad_day else str(d)
    mon = MONTHS_SHORT[m - 1] if 1 <= m <= 12 else "Dec"
    return f"{d_str}-{mon}"


def get_iso_weekday(iso: str) -> str:
    if not iso or len(iso) < 10:
        return "Mon"
    try:
        parts = iso[:10].split("-")
        d_obj = dt.date(int(parts[0]), int(parts[1]), int(parts[2]))
        sun_zero_idx = (d_obj.weekday() + 1) % 7
        return WEEKDAYS_SHORT[sun_zero_idx]
    except Exception:
        return "Mon"


def aoa_to_objects(
    aoa: Sequence[Sequence[Any]], header_row_idx: int
) -> Tuple[List[str], List[Dict[str, Any]]]:
    if not aoa or header_row_idx >= len(aoa):
        return [], []
    raw_headers = aoa[header_row_idx] or []
    headers: List[str] = []
    for i, h in enumerate(raw_headers):
        if h is None or str(h).strip() == "":
            headers.append(f"Unnamed_{i}")
        elif isinstance(h, (int, float)) and not isinstance(h, bool) and 20000 < h < 90000:
            iso = parse_excel_date_to_iso(h)
            headers.append(iso if iso else str(h).strip())
        else:
            headers.append(str(h).strip())

    rows: List[Dict[str, Any]] = []
    for r in range(header_row_idx + 1, len(aoa)):
        row_arr = aoa[r] or []
        if all(v is None or str(v).strip() == "" for v in row_arr):
            continue
        obj: Dict[str, Any] = {}
        for c_idx, h in enumerate(headers):
            obj[h] = row_arr[c_idx] if c_idx < len(row_arr) else None
        rows.append(obj)
    return headers, rows


def _first_sheet_aoa(wb_dict: Dict[str, Any]) -> List[List[Any]]:
    names = wb_dict.get("SheetNames") or []
    if not names:
        return []
    return (wb_dict.get("Sheets") or {}).get(names[0]) or []


def read_excel_smart_header(
    wb_dict: Dict[str, Any], expected_keywords: Sequence[str], max_scan_rows: int = 30
) -> Tuple[List[str], List[Dict[str, Any]]]:
    expected_norm = [re.sub(r"\s+", " ", k).strip().lower() for k in expected_keywords]
    sheets = wb_dict.get("Sheets") or {}
    for sheet in wb_dict.get("SheetNames") or []:
        aoa = sheets.get(sheet) or []
        limit = min(max_scan_rows, len(aoa))
        for r in range(limit):
            row_vals = [
                re.sub(r"\s+", " ", str(v)).strip().lower()
                for v in (aoa[r] or [])
                if v is not None
            ]
            matches = sum(1 for kw in expected_norm if any(rv == kw or kw in rv for rv in row_vals))
            if matches >= 2:
                return aoa_to_objects(aoa, r)
    return aoa_to_objects(_first_sheet_aoa(wb_dict), 0)


# ============================================================================
# CRM ROLLOVER ENGINE + CRM_Weekly_Rollover_Plan.xlsx GENERATOR
# ============================================================================
def find_crm_header_and_cols(
    aoa: Sequence[Sequence[Any]],
) -> Tuple[Optional[int], Optional[int], Optional[int], Optional[int], Dict[int, int]]:
    limit = min(20, len(aoa))
    for r_idx in range(limit):
        row_strs = [
            re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""
            for v in (aoa[r_idx] or [])
        ]
        if any("part no" in c for c in row_strs) and any("description" in c for c in row_strs):
            part_col = next((i for i, c in enumerate(row_strs) if "part no" in c), None)
            desc_col = next((i for i, c in enumerate(row_strs) if "description" in c), None)

            row_type_col: Optional[int] = None
            for check_r in (r_idx, r_idx + 1):
                if check_r < len(aoa):
                    chk_strs = [
                        re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""
                        for v in (aoa[check_r] or [])
                    ]
                    idx = next(
                        (
                            i
                            for i, c in enumerate(chk_strs)
                            if "prodn/ shift" in c
                            or "prodn/shift" in c
                            or ("prodn" in c and "shift" in c)
                        ),
                        -1,
                    )
                    if idx >= 0:
                        row_type_col = idx
                        break

            wk_cols: Dict[int, int] = {}
            for check_r in (r_idx, r_idx + 1):
                if check_r < len(aoa):
                    chk_strs = [
                        re.sub(r"\s+", " ", str(v)).strip().lower() if v is not None else ""
                        for v in (aoa[check_r] or [])
                    ]
                    for w_num in range(1, 7):
                        wk_prefix = f"wk0{w_num}"
                        for c_i, cell_s in enumerate(chk_strs):
                            if cell_s.startswith(wk_prefix) and w_num not in wk_cols:
                                wk_cols[w_num] = c_i
                                break
                if wk_cols:
                    break

            if row_type_col is None and 1 in wk_cols and wk_cols[1] > 0:
                row_type_col = wk_cols[1] - 1

            return r_idx, part_col, desc_col, row_type_col, wk_cols

    return None, None, None, None, {}


def load_calendar_records(
    cal_wb: Optional[Dict[str, Any]],
) -> Tuple[List[Dict[str, Any]], int]:
    if not cal_wb:
        return [], 25
    headers, rows = aoa_to_objects(_first_sheet_aoa(cal_wb), 0)
    c_date = find_col(headers, ["Date", "Calendar Date", "Day"])
    c_work = find_col(headers, ["Is_Working", "Working Day", "Working", "Status", "Work"])
    c_week = find_col(headers, ["Week no", "Week No", "Week", "Week_No"])

    if not c_date:
        return [], 25

    parsed: List[Dict[str, Any]] = []
    for r in rows:
        d_iso = parse_excel_date_to_iso(r.get(c_date))
        if not d_iso:
            continue
        is_w = 1
        if c_work:
            raw_w = r.get(c_work)
            if isinstance(raw_w, (int, float)) and not isinstance(raw_w, bool):
                is_w = 1 if raw_w > 0 else 0
            else:
                s_w = str(raw_w or "").strip().lower()
                is_w = 1 if s_w in ("1", "yes", "true", "w", "working") else 0
        wk_no = 0
        if c_week and r.get(c_week) is not None:
            m = re.search(r"(\d+)", str(r.get(c_week)))
            if m:
                wk_no = int(m.group(1))
        if wk_no <= 0:
            day_of_month = int(d_iso.split("-")[2])
            wk_no = ((day_of_month - 1) // 7) + 1
        parsed.append({"date": d_iso, "is_working": is_w, "week_no": wk_no})

    parsed.sort(key=lambda x: x["date"])
    cum_work = 0
    records: List[Dict[str, Any]] = []
    for p in parsed:
        cum_work += p["is_working"]
        records.append(
            {
                "date": p["date"],
                "display": format_iso_to_display(p["date"]),
                "short_date": format_iso_to_short(p["date"], False),
                "is_working": p["is_working"],
                "week_no": p["week_no"],
                "cum_work_days": cum_work,
            }
        )
    return records, (cum_work if cum_work > 0 else 25)


def load_mb51_records(mb51_wb: Dict[str, Any]) -> List[Dict[str, Any]]:
    headers, rows = aoa_to_objects(_first_sheet_aoa(mb51_wb), 0)
    c_part = find_col(
        headers,
        ["Material", "Material Number", "Part Number", "Part #", "Product Number"],
        True,
        "Mb51.xlsx",
    )
    c_desc = find_col(headers, ["Material Description", "Description", "Product Name"])
    c_mvt = find_col(
        headers, ["Movement type", "Movement Type", "MvT", "BWART"], True, "Mb51.xlsx"
    )
    c_qty = find_col(
        headers,
        ["Quantity in UnE", "Quantity", "Qty in Un. of Entry", "Qty"],
        True,
        "Mb51.xlsx",
    )
    c_pdate = find_col(
        headers, ["Posting Date", "Date", "Entry Date", "Doc. Date"], True, "Mb51.xlsx"
    )

    assert c_part and c_mvt and c_qty and c_pdate
    result: List[Dict[str, Any]] = []
    for r in rows:
        part = clean_part_no(r.get(c_part))
        mvt = int(round(to_float(r.get(c_mvt))))
        if not part or mvt not in (101, 102):
            continue
        raw_q = abs(to_float(r.get(c_qty)))
        qty = -raw_q if mvt == 102 else raw_q
        date = parse_excel_date_to_iso(r.get(c_pdate))
        desc = clean_str(r.get(c_desc)) if c_desc else ""
        result.append({"part": part, "desc": desc, "mvt": mvt, "qty": qty, "date": date})
    return result


def load_mb52_plant_stock(mb52_wb: Optional[Dict[str, Any]]) -> Dict[str, float]:
    if not mb52_wb:
        return {}
    try:
        headers, rows = aoa_to_objects(_first_sheet_aoa(mb52_wb), 0)
        c_part = find_col(
            headers, ["Material", "Material Number", "Part Number", "Part #", "Product Number"]
        )
        c_unr = find_col(
            headers, ["Unrestricted", "Unrestricted Use", "Valuated Unrestricted-Use Stock"]
        )
        c_qi = find_col(
            headers, ["In Quality Insp.", "Quality Inspection", "Qual. Inspection"]
        )
        c_blk = find_col(headers, ["Blocked", "Blocked Stock"])
        if not c_part:
            return {}
        stock_map: Dict[str, float] = {}
        for r in rows:
            part = clean_part_no(r.get(c_part))
            if not part:
                continue
            unr = to_float(r.get(c_unr)) if c_unr else 0.0
            qi = to_float(r.get(c_qi)) if c_qi else 0.0
            blk = to_float(r.get(c_blk)) if c_blk else 0.0
            stock_map[part] = stock_map.get(part, 0.0) + unr + qi + blk
        return stock_map
    except Exception:
        return {}


def compute_crm_rollover_data(
    bundle: WorkbookBundle, period_ym: str = "", ref_date_iso: Optional[str] = None
) -> Optional[Dict[str, Any]]:
    crm_wb = bundle.singletons.get("crm")
    cal_wb = bundle.singletons.get("calendar")
    mb51_wb = bundle.singletons.get("mb51")
    if not crm_wb or not cal_wb or not mb51_wb:
        return None

    cal_records, _ = load_calendar_records(cal_wb)
    if not cal_records:
        return None

    mb51_rows = load_mb51_records(mb51_wb)
    valid_dates = sorted({m["date"] for m in mb51_rows if m["date"]})
    today_iso = ref_date_iso or (valid_dates[-1] if valid_dates else cal_records[0]["date"])
    date_to_week: Dict[str, int] = {c["date"]: c["week_no"] for c in cal_records}
    if today_iso in date_to_week:
        current_week = date_to_week[today_iso] or 1
    else:
        prior = [c for c in cal_records if c["date"] <= today_iso]
        current_week = prior[-1]["week_no"] if prior else cal_records[0]["week_no"]

    actual_wk_map: Dict[str, float] = {}
    actual_day_map: Dict[str, float] = {}
    for m in mb51_rows:
        if not m["date"] or m["date"] > today_iso:
            continue
        w_no = date_to_week.get(m["date"], 0)
        if w_no > 0:
            k = f"{m['part']}::{w_no}"
            actual_wk_map[k] = actual_wk_map.get(k, 0.0) + m["qty"]
        dk = f"{m['part']}::{m['date']}"
        actual_day_map[dk] = actual_day_map.get(dk, 0.0) + m["qty"]

    crm_records: List[Dict[str, Any]] = []
    sheets = crm_wb.get("Sheets") or {}
    for sheet_name in crm_wb.get("SheetNames") or []:
        aoa = sheets.get(sheet_name) or []
        if not aoa:
            continue
        hdr_idx, part_col, desc_col, row_type_col, wk_cols = find_crm_header_and_cols(aoa)
        if hdr_idx is None or not wk_cols:
            continue

        line_name = sheet_name.strip()
        current_part = ""
        current_desc = ""
        for r_idx in range(hdr_idx + 1, len(aoa)):
            row = aoa[r_idx] or []
            raw_part = (
                clean_part_no(row[part_col])
                if part_col is not None and part_col < len(row)
                else ""
            )
            raw_desc = (
                re.sub(r"\s+", " ", str(row[desc_col])).strip()
                if desc_col is not None and desc_col < len(row) and row[desc_col] is not None
                else ""
            )
            row_type = (
                str(row[row_type_col]).strip().lower()
                if row_type_col is not None and row_type_col < len(row) and row[row_type_col] is not None
                else ""
            )

            if raw_part:
                current_part = raw_part
                current_desc = raw_desc
            if not current_part or row_type != "plan":
                continue

            base_wk_plans: Dict[int, float] = {}
            for w_num, c_idx in wk_cols.items():
                base_wk_plans[w_num] = to_float(row[c_idx]) if c_idx < len(row) else 0.0

            crm_records.append(
                {
                    "line": line_name,
                    "part": current_part,
                    "desc": current_desc,
                    "base_wk_plans": base_wk_plans,
                }
            )

    all_weeks = sorted({c["week_no"] for c in cal_records})
    wk_working_days: Dict[int, int] = {}
    wk_date_ranges: Dict[int, str] = {}
    for w in all_weeks:
        days_in_w = [c for c in cal_records if c["week_no"] == w]
        wk_working_days[w] = sum(d["is_working"] for d in days_in_w)
        if days_in_w:
            wk_date_ranges[w] = (
                f"{format_iso_to_short(days_in_w[0]['date'])} to "
                f"{format_iso_to_short(days_in_w[-1]['date'])}"
            )

    summary_rows: List[Dict[str, Any]] = []
    daily_plan_rows: List[Dict[str, Any]] = []

    for rec in crm_records:
        row_summary: Dict[str, Any] = {
            "Line": rec["line"],
            "Part no.": rec["part"],
            "Description": rec["desc"],
        }
        prev_delta = 0.0
        tot_base_plan = 0.0
        tot_adj_plan = 0.0
        tot_actual = 0.0

        for w_no in all_weeks:
            base_p = float(rec["base_wk_plans"].get(w_no, 0.0))
            if w_no < current_week:
                carryover = 0.0 if w_no == 1 else prev_delta
                adj_p = base_p + carryover
                act_q = float(actual_wk_map.get(f"{rec['part']}::{w_no}", 0.0))
                raw_delta: Optional[float] = adj_p - act_q
                prev_delta = raw_delta
            elif w_no == current_week:
                carryover = 0.0 if w_no == 1 else prev_delta
                adj_p = base_p + carryover
                act_q = float(actual_wk_map.get(f"{rec['part']}::{w_no}", 0.0))
                raw_delta = adj_p - act_q
                prev_delta = 0.0
            else:
                carryover = 0.0
                adj_p = base_p
                act_q = 0.0
                raw_delta = None
                prev_delta = 0.0

            tot_base_plan += base_p
            tot_adj_plan += adj_p
            tot_actual += act_q

            row_summary[f"W{w_no}_Base_Plan"] = num_round(base_p, 2)
            row_summary[f"W{w_no}_Carryover"] = num_round(carryover, 2)
            row_summary[f"W{w_no}_Adj_Plan"] = num_round(adj_p, 2)
            row_summary[f"W{w_no}_Actual"] = num_round(act_q, 2) if w_no <= current_week else None
            row_summary[f"W{w_no}_Delta"] = num_round(raw_delta, 2) if raw_delta is not None else None

            wk_days = [c for c in cal_records if c["week_no"] == w_no]
            n_work = wk_working_days.get(w_no, 0)
            daily_target = (adj_p / n_work) if n_work > 0 else 0.0

            for d_row in wk_days:
                d_plan = daily_target if d_row["is_working"] == 1 else 0.0
                d_act = (
                    float(actual_day_map.get(f"{rec['part']}::{d_row['date']}", 0.0))
                    if d_row["date"] <= today_iso
                    else None
                )
                daily_plan_rows.append(
                    {
                        "Line": rec["line"],
                        "Part no.": rec["part"],
                        "Description": rec["desc"],
                        "Date": d_row["date"],
                        "Display_Date": d_row["display"],
                        "Week no": w_no,
                        "Is_Working": d_row["is_working"],
                        "Daily_Adj_Plan": num_round(d_plan, 2),
                        "Daily_Actual": num_round(d_act, 2) if d_act is not None else None,
                    }
                )

        row_summary["Total_Base_Plan"] = num_round(tot_base_plan, 2)
        row_summary["Total_Adj_Plan"] = num_round(tot_adj_plan, 2)
        row_summary["Total_Actual_TD"] = num_round(tot_actual, 2)
        summary_rows.append(row_summary)

    rollover_meta = {
        "period_ym": period_ym,
        "today_date": today_iso,
        "active_week": current_week,
        "weeks": [
            {
                "week_no": w,
                "range": wk_date_ranges.get(w, ""),
                "working_days": wk_working_days.get(w, 0),
            }
            for w in all_weeks
        ],
        "lines": sorted({r["Line"] for r in summary_rows}),
    }
    return {
        "ref_date": today_iso,
        "active_week": current_week,
        "meta": rollover_meta,
        "rows": summary_rows,
        "daily_rows": daily_plan_rows,
    }


def read_all_production_plan_sheets(plan_wb: Dict[str, Any]) -> List[Dict[str, Any]]:
    expected_norm = ["date", "mini factory", "product number", "product name", "total"]
    consolidated: List[Dict[str, Any]] = []
    sheets = plan_wb.get("Sheets") or {}

    for sheet in plan_wb.get("SheetNames") or []:
        aoa = sheets.get(sheet) or []
        if not aoa:
            continue
        header_idx: Optional[int] = None
        for r in range(min(25, len(aoa))):
            row_vals = [
                re.sub(r"\s+", " ", str(v)).strip().lower()
                for v in (aoa[r] or [])
                if v is not None
            ]
            matches = sum(1 for kw in expected_norm if any(rv == kw or kw in rv for rv in row_vals))
            if matches >= 2:
                header_idx = r
                break
        if header_idx is None:
            continue

        headers, rows = aoa_to_objects(aoa, header_idx)
        c_date = find_col(headers, ["Date", "Plan Date", "Posting Date"])
        c_mf = find_col(headers, ["Mini Factory", "Minifactory", "Mini-Factory", "MF", "Plant"])
        c_line = find_col(headers, ["Line", "Production Line"])
        c_part = find_col(
            headers, ["Product Number", "Part Number", "Part #", "Material Number", "Material"]
        )
        c_name = find_col(
            headers, ["Product Name / Shifts", "Product Name", "Description", "Products"]
        )
        c_tot = find_col(headers, ["Total", "Production Plan", "Plan", "Plan Qty"])
        if not c_part:
            continue

        c_shift_a = next(
            (
                col
                for col in headers
                if col.strip().upper() in {"A", "SHIFT A", "SHIFT_A", "S1", "1ST SHIFT"}
            ),
            None,
        )
        c_shift_b = next(
            (
                col
                for col in headers
                if col.strip().upper() in {"B", "SHIFT B", "SHIFT_B", "S2", "2ND SHIFT"}
            ),
            None,
        )
        c_shift_c = next(
            (
                col
                for col in headers
                if col.strip().upper() in {"C", "SHIFT C", "SHIFT_C", "S3", "3RD SHIFT"}
            ),
            None,
        )

        last_date_iso = ""
        last_mf = sheet.strip()

        for r in rows:
            part = clean_part_no(r.get(c_part))
            if not part:
                continue
            if c_mf:
                raw_mf = clean_str(r.get(c_mf))
                if is_valid_mf(raw_mf):
                    last_mf = raw_mf
            mf = last_mf if is_valid_mf(last_mf) else sheet.strip()

            if c_date:
                d_iso = parse_excel_date_to_iso(r.get(c_date))
                if d_iso:
                    last_date_iso = d_iso

            s_a = max(0.0, to_float(r.get(c_shift_a))) if c_shift_a else 0.0
            s_b = max(0.0, to_float(r.get(c_shift_b))) if c_shift_b else 0.0
            s_c = max(0.0, to_float(r.get(c_shift_c))) if c_shift_c else 0.0
            sh_sum = s_a + s_b + s_c
            tot_val = max(0.0, to_float(r.get(c_tot))) if c_tot else 0.0
            plan_qty = sh_sum if (tot_val == 0 and sh_sum > 0) else (sh_sum if sh_sum > 0 else tot_val)
            if sh_sum == 0 and tot_val > 0:
                s_a = round(tot_val * 0.38, 0)
                s_b = round(tot_val * 0.35, 0)
                s_c = max(0.0, num_round(tot_val - s_a - s_b, 2))

            consolidated.append(
                {
                    "part": part,
                    "mf": mf,
                    "line": clean_str(r.get(c_line)) if c_line else "",
                    "name": clean_str(r.get(c_name)) if c_name else "",
                    "shift_a": num_round(s_a, 2),
                    "shift_b": num_round(s_b, 2),
                    "shift_c": num_round(s_c, 2),
                    "plan_qty": num_round(plan_qty, 2),
                    "date": last_date_iso,
                    "source": "EXCEL",
                }
            )
    return consolidated


def merge_production_plan_rows(
    excel_rows: Sequence[Dict[str, Any]],
    manual_rows: Sequence[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """Merge Excel Production Plan rows with manual DB entries (manual overrides matching Date::MF::Part)."""
    merged_map: Dict[str, Dict[str, Any]] = {}
    for pr in excel_rows:
        date_val = str(pr.get("date") or "")
        mf_val = str(pr.get("mf") or "")
        part_val = str(pr.get("part") or "")
        key = f"{date_val}::{normalize_mf_scope(mf_val) or mf_val}::{part_val}"
        if key not in merged_map:
            merged_map[key] = {
                "part": part_val,
                "mf": mf_val,
                "line": str(pr.get("line") or ""),
                "name": str(pr.get("name") or ""),
                "shift_a": num_round(float(pr.get("shift_a") or 0), 2),
                "shift_b": num_round(float(pr.get("shift_b") or 0), 2),
                "shift_c": num_round(float(pr.get("shift_c") or 0), 2),
                "plan_qty": num_round(float(pr.get("plan_qty") or 0), 2),
                "date": date_val,
                "source": "EXCEL",
            }
        else:
            existing = merged_map[key]
            existing["shift_a"] = num_round(existing["shift_a"] + float(pr.get("shift_a") or 0), 2)
            existing["shift_b"] = num_round(existing["shift_b"] + float(pr.get("shift_b") or 0), 2)
            existing["shift_c"] = num_round(existing["shift_c"] + float(pr.get("shift_c") or 0), 2)
            existing["plan_qty"] = num_round(existing["plan_qty"] + float(pr.get("plan_qty") or 0), 2)

    for mr in manual_rows:
        date_val = str(mr.get("date") or "")
        mf_val = str(mr.get("mf") or "")
        part_val = str(mr.get("part") or "")
        s_a = num_round(float(mr.get("shift_a") or 0), 2)
        s_b = num_round(float(mr.get("shift_b") or 0), 2)
        s_c = num_round(float(mr.get("shift_c") or 0), 2)
        total = num_round(float(mr.get("plan_qty") or (s_a + s_b + s_c)), 2)
        key = f"{date_val}::{normalize_mf_scope(mf_val) or mf_val}::{part_val}"
        merged_map[key] = {
            "part": part_val,
            "mf": mf_val,
            "line": str(mr.get("line") or mf_val),
            "name": str(mr.get("name") or part_val),
            "shift_a": s_a,
            "shift_b": s_b,
            "shift_c": s_c,
            "plan_qty": total,
            "date": date_val,
            "source": "MANUAL",
        }

    return sorted(
        merged_map.values(),
        key=lambda r: (str(r.get("date") or ""), str(r.get("mf") or ""), str(r.get("part") or "")),
    )


def build_critical_rmpm_payload(
    rmpm_wb: Optional[Dict[str, Any]],
    mb52_wb: Optional[Dict[str, Any]],
    mb51_rows: Sequence[Dict[str, Any]],
    default_cutoff_iso: str,
) -> Dict[str, Any]:
    if not rmpm_wb:
        return {
            "available": False,
            "cutoff_date": default_cutoff_iso,
            "dates": [],
            "weeks": [],
            "suppliers": [],
            "part1": [],
            "part2": [],
            "hyundai": [],
            "solean": [],
        }

    mb52_stock_map = load_mb52_plant_stock(mb52_wb)
    actual_day_map: Dict[str, float] = {}
    for m in mb51_rows:
        if not m["date"]:
            continue
        k = f"{m['part']}::{m['date']}"
        actual_day_map[k] = actual_day_map.get(k, 0.0) + m["qty"]

    s1_headers, s1_rows = read_excel_smart_header(
        rmpm_wb, ["Part Number", "Supplier", "Plant Stock"]
    )

    date_cols: List[Dict[str, str]] = []
    week_meta_map: Dict[str, Dict[str, Any]] = {}
    for col in s1_headers:
        d_iso = parse_excel_date_to_iso(col)
        if d_iso and int(d_iso[:4]) >= 2020:
            d_short = format_iso_to_short(d_iso, True)
            d_wd = get_iso_weekday(d_iso)
            day_num = int(d_iso.split("-")[2])
            w_num = ((day_num - 1) // 7) + 1
            w_id = f"W{w_num}"
            date_cols.append(
                {"origCol": col, "dIso": d_iso, "dShort": d_short, "dWd": d_wd, "wId": w_id}
            )
            if w_id not in week_meta_map:
                week_meta_map[w_id] = {
                    "id": w_id,
                    "label": f"Week {w_num}",
                    "start_short": d_short,
                    "end_short": d_short,
                    "dates": [],
                }
            week_meta_map[w_id]["end_short"] = d_short
            week_meta_map[w_id]["dates"].append(d_iso)

    weeks_list: List[Dict[str, Any]] = []
    for w_id in sorted(week_meta_map.keys(), key=lambda x: int(x[1:])):
        wm = week_meta_map[w_id]
        wm["range_label"] = f"{wm['label']} ({wm['start_short']} \u2013 {wm['end_short']})"
        weeks_list.append(wm)

    cutoff_iso = default_cutoff_iso or (date_cols[-1]["dIso"] if date_cols else "")

    c_sr = find_col(s1_headers, ["Sr. No", "Sr", "S.No"])
    c_pno = find_col(
        s1_headers, ["Part Number", "Part #", "Material"], True, "Critical_RMPM_Input.xlsx"
    )
    assert c_pno
    c_desc = find_col(s1_headers, ["Part Description", "Description", "Part Name"])
    c_supp = find_col(s1_headers, ["Supplier"])
    c_proj = find_col(s1_headers, ["Project"])
    c_comm = find_col(s1_headers, ["Month Commitment", "Commitment"])
    c_stk = find_col(s1_headers, ["Plant Stock", "Stock"])
    c_sub = find_col(s1_headers, ["Stock / Sub-Note", "Sub-Note", "Sub Note"])
    c_rem = find_col(s1_headers, ["Remark", "Status"])
    c_reas = find_col(s1_headers, ["Reason"])
    c_act = find_col(s1_headers, ["Action Plan", "Action"])
    c_resp = find_col(s1_headers, ["Responsible / Support", "Responsible"])

    part1_items: List[Dict[str, Any]] = []
    for idx, r in enumerate(s1_rows):
        pno = clean_part_no(r.get(c_pno))
        if not pno:
            continue
        p_low = pno.lower()
        if "critical" in p_low or "solean" in p_low or "hyundai" in p_low:
            continue

        sr_no = (
            int(round(to_float(r.get(c_sr))))
            if (c_sr and r.get(c_sr) is not None)
            else (idx + 1)
        )
        desc = clean_str(r.get(c_desc)) if c_desc else ""
        supp = clean_str(r.get(c_supp)) if c_supp else ""
        proj = clean_str(r.get(c_proj)) if c_proj else ""

        sheet_stock = to_float(r.get(c_stk)) if c_stk else 0.0
        has_mb52 = pno in mb52_stock_map
        stock = mb52_stock_map[pno] if has_mb52 else sheet_stock
        stock_src = "MB52" if has_mb52 else "Input"

        subnote = clean_str(r.get(c_sub)) if c_sub else ""
        remark = clean_str(r.get(c_rem)) if c_rem else "Monitor"
        reason = clean_str(r.get(c_reas)) if c_reas else ""
        action = clean_str(r.get(c_act)) if c_act else ""
        resp = clean_str(r.get(c_resp)) if c_resp else ""

        daily_series: List[Dict[str, Any]] = []
        week_agg: Dict[str, Dict[str, Any]] = {
            w["id"]: {
                "week_id": w["id"],
                "plan": 0.0,
                "actual": 0.0,
                "has_elapsed": False,
                "cum_var": 0.0,
            }
            for w in weeks_list
        }

        cum_short_excess = 0.0
        tot_plan_month = 0.0
        plan_till_date = 0.0
        actual_till_date = 0.0
        tot_actual_month = 0.0

        for dc in date_cols:
            orig_col = dc["origCol"]
            d_iso = dc["dIso"]
            d_short = dc["dShort"]
            d_wd = dc["dWd"]
            w_id = dc["wId"]

            p_q = to_float(r.get(orig_col))
            a_q = float(actual_day_map.get(f"{pno}::{d_iso}", 0.0))
            is_elapsed = (not cutoff_iso) or (d_iso <= cutoff_iso)

            tot_plan_month += p_q
            tot_actual_month += a_q
            if is_elapsed:
                plan_till_date += p_q
                actual_till_date += a_q
                cum_short_excess += a_q - p_q
            else:
                cum_short_excess += 0.0 - p_q

            daily_series.append(
                {
                    "date": d_iso,
                    "short_date": d_short,
                    "weekday": d_wd,
                    "week_id": w_id,
                    "is_sunday": d_wd.lower().startswith("sun"),
                    "is_elapsed": is_elapsed,
                    "plan": num_round(p_q, 2),
                    "actual": num_round(a_q, 2) if is_elapsed else None,
                    "cum_var": num_round(cum_short_excess, 2),
                }
            )

            week_agg[w_id]["plan"] += p_q
            if is_elapsed:
                week_agg[w_id]["actual"] += a_q
                week_agg[w_id]["has_elapsed"] = True
            week_agg[w_id]["cum_var"] = num_round(cum_short_excess, 2)

        weekly_series = [
            {
                "week_id": w["id"],
                "plan": num_round(week_agg[w["id"]]["plan"], 2),
                "actual": (
                    num_round(week_agg[w["id"]]["actual"], 2)
                    if week_agg[w["id"]]["has_elapsed"]
                    else None
                ),
                "cum_var": week_agg[w["id"]]["cum_var"],
            }
            for w in weeks_list
        ]

        comm_val = to_float(r.get(c_comm)) if c_comm else tot_plan_month
        if comm_val <= 0:
            comm_val = tot_plan_month

        adherence_pct = (
            (actual_till_date / plan_till_date) * 100.0
            if plan_till_date > 0
            else (100.0 if actual_till_date > 0 else 0.0)
        )
        avg_daily_req = (tot_plan_month / 25.0) if tot_plan_month > 0 else 0.0
        coverage_days = (stock / avg_daily_req) if avg_daily_req > 0 else 99.0

        part1_items.append(
            {
                "sr": sr_no,
                "part": pno,
                "desc": desc,
                "supplier": supp,
                "project": proj,
                "commitment": num_round(comm_val, 2),
                "stock": num_round(stock, 2),
                "stock_src": stock_src,
                "subnote": subnote,
                "remark": remark or ("Critical" if coverage_days < 3 else "Monitor"),
                "reason": reason,
                "action": action,
                "responsible": resp,
                "tot_plan": num_round(tot_plan_month, 2),
                "plan_td": num_round(plan_till_date, 2),
                "actual_td": num_round(actual_till_date, 2),
                "tot_actual": num_round(tot_actual_month, 2),
                "var_td": num_round(actual_till_date - plan_till_date, 2),
                "adherence_pct": num_round(adherence_pct, 1),
                "coverage_days": num_round(coverage_days, 1),
                "weekly": weekly_series,
                "daily": daily_series,
            }
        )

    sheet_names: List[str] = rmpm_wb.get("SheetNames") or []
    sheets_dict: Dict[str, List[List[Any]]] = rmpm_wb.get("Sheets") or {}

    # Sheet 2: Additional_Critical_Parts
    s2_name = next(
        (s for s in sheet_names if "additional" in s.lower()),
        sheet_names[1] if len(sheet_names) > 1 else None,
    )
    part2_items: List[Dict[str, Any]] = []
    if s2_name and s2_name in sheets_dict:
        aoa2 = sheets_dict[s2_name] or []
        hdr2 = 2 if len(aoa2) > 2 else 0
        h2, r2 = aoa_to_objects(aoa2, hdr2)
        c2_pno = find_col(h2, ["Part Number", "Part #"])
        c2_desc = find_col(h2, ["Part Description", "Description"])
        c2_supp = find_col(h2, ["Supplier"])
        c2_stk = find_col(h2, ["Current Stock", "Stock"])
        c2_eta = find_col(h2, ["ETA / Supply Status & Remarks", "ETA", "Remarks"])
        c2_st = find_col(h2, ["Status"])
        if c2_pno:
            for idx, row in enumerate(r2):
                pno = clean_part_no(row.get(c2_pno))
                if not pno:
                    continue
                sheet_stk = to_float(row.get(c2_stk)) if c2_stk else 0.0
                has_mb52 = pno in mb52_stock_map
                final_stk = mb52_stock_map[pno] if has_mb52 else sheet_stk
                part2_items.append(
                    {
                        "sr": idx + 1,
                        "part": pno,
                        "desc": clean_str(row.get(c2_desc)) if c2_desc else "",
                        "supplier": clean_str(row.get(c2_supp)) if c2_supp else "",
                        "stock": num_round(final_stk, 2),
                        "stock_src": "MB52" if has_mb52 else "Input",
                        "eta": clean_str(row.get(c2_eta)) if c2_eta else "",
                        "status": clean_str(row.get(c2_st)) if c2_st else "Critical",
                    }
                )

    # Sheet 3: Hyundai_Stock
    s3_name = next(
        (s for s in sheet_names if "hyundai" in s.lower()),
        sheet_names[2] if len(sheet_names) > 2 else None,
    )
    hyundai_items: List[Dict[str, Any]] = []
    if s3_name and s3_name in sheets_dict:
        aoa3 = sheets_dict[s3_name] or []
        hdr3 = 2 if len(aoa3) > 2 else 0
        h3, r3 = aoa_to_objects(aoa3, hdr3)
        c3_proj = find_col(h3, ["Project / Customer", "Project", "Customer"])
        c3_hmi = find_col(h3, ["HMI / Hitro Stock", "HMI/Hitro Stock", "HMI"])
        c3_trn = find_col(h3, ["Transit Stock", "Transit"])
        c3_req = find_col(h3, ["Daily Requirement", "Requirement"])
        if c3_hmi:
            for row in r3:
                proj = clean_str(row.get(c3_proj)) if c3_proj else "Hyundai"
                if not proj or "threshold" in proj.lower():
                    continue
                hmi = to_float(row.get(c3_hmi))
                trn = to_float(row.get(c3_trn)) if c3_trn else 0.0
                req = to_float(row.get(c3_req)) if c3_req else 720.0
                if hmi == 0 and trn == 0:
                    continue
                tot = hmi + trn
                hmi_days = num_round(hmi / req, 2) if req > 0 else 0
                trn_days = num_round(trn / req, 2) if req > 0 else 0
                tot_days = num_round(tot / req, 2) if req > 0 else 0
                alert = "Red" if tot_days < 6.5 else ("Yellow" if tot_days <= 8.0 else "Green")
                hyundai_items.append(
                    {
                        "project": proj,
                        "hmi_stock": num_round(hmi, 2),
                        "transit_stock": num_round(trn, 2),
                        "total_stock": num_round(tot, 2),
                        "daily_req": num_round(req, 2),
                        "hmi_days": hmi_days,
                        "transit_days": trn_days,
                        "total_days": tot_days,
                        "alert": alert,
                    }
                )

    # Sheet 4: Solean_Stock
    s4_name = next(
        (s for s in sheet_names if "solean" in s.lower()),
        sheet_names[3] if len(sheet_names) > 3 else None,
    )
    solean_items: List[Dict[str, Any]] = []
    if s4_name and s4_name in sheets_dict:
        aoa4 = sheets_dict[s4_name] or []
        hdr4 = 2 if len(aoa4) > 2 else 0
        h4, r4 = aoa_to_objects(aoa4, hdr4)
        c4_supp = find_col(h4, ["Supplier"])
        c4_part = find_col(h4, ["Part / Item", "Part", "Item"])
        c4_stk = find_col(h4, ["Stock at Solean", "Stock"])
        c4_rec = find_col(h4, ["Monthly Receipt", "Receipt"])
        c4_rem = find_col(h4, ["Remarks", "Remark"])
        if c4_part:
            for row in r4:
                item_name = clean_str(row.get(c4_part))
                if not item_name:
                    continue
                stk = to_float(row.get(c4_stk)) if c4_stk else 0.0
                rec = to_float(row.get(c4_rec)) if c4_rec else 0.0
                solean_items.append(
                    {
                        "supplier": clean_str(row.get(c4_supp)) if c4_supp else "SOLEAN",
                        "item": item_name,
                        "stock_at_solean": num_round(stk, 2),
                        "monthly_receipt": num_round(rec, 2),
                        "total_available": num_round(stk + rec, 2),
                        "remarks": clean_str(row.get(c4_rem)) if c4_rem else "",
                    }
                )

    return {
        "available": True,
        "cutoff_date": cutoff_iso,
        "dates": [
            {
                "iso": d["dIso"],
                "short": d["dShort"],
                "weekday": d["dWd"],
                "week_id": d["wId"],
                "is_sun": d["dWd"].lower().startswith("sun"),
            }
            for d in date_cols
        ],
        "weeks": weeks_list,
        "suppliers": sorted({x["supplier"] for x in part1_items if x["supplier"]}),
        "part1": part1_items,
        "part2": part2_items,
        "hyundai": hyundai_items,
        "solean": solean_items,
    }


def build_crm_rollover_payload(
    crm_wb: Optional[Dict[str, Any]],
    cal_records: Sequence[Dict[str, Any]],
    mb51_rows: Sequence[Dict[str, Any]],
    master_map: Dict[str, Dict[str, str]],
    price_map: Dict[str, float],
    default_cutoff_iso: str,
) -> Dict[str, Any]:
    if not crm_wb or not cal_records:
        return {
            "available": False,
            "cutoff_date": default_cutoff_iso,
            "cutoff_week": 1,
            "weeks": [],
            "lines": [],
            "rows": [],
            "daily_plan_map": {},
            "part_meta_map": {},
        }

    date_to_week: Dict[str, int] = {c["date"]: c["week_no"] for c in cal_records}
    all_weeks = sorted({c["week_no"] for c in cal_records if c["week_no"] > 0})
    wk_working_days: Dict[int, int] = {}
    wk_date_ranges: Dict[int, str] = {}
    for w in all_weeks:
        grp = [c for c in cal_records if c["week_no"] == w]
        wk_working_days[w] = sum(d["is_working"] for d in grp)
        if grp:
            wk_date_ranges[w] = (
                f"{format_iso_to_short(grp[0]['date'])} \u2013 "
                f"{format_iso_to_short(grp[-1]['date'])}"
            )

    actual_part_wk_map: Dict[str, float] = {}
    for m in mb51_rows:
        if default_cutoff_iso and m["date"] and m["date"] > default_cutoff_iso:
            continue
        w_no = date_to_week.get(m["date"], 0)
        if w_no > 0:
            k = f"{m['part']}::{w_no}"
            actual_part_wk_map[k] = actual_part_wk_map.get(k, 0.0) + m["qty"]

    cutoff_week = (
        date_to_week[default_cutoff_iso]
        if (default_cutoff_iso and default_cutoff_iso in date_to_week)
        else 1
    )

    raw_crm_items: List[Dict[str, Any]] = []
    sheets = crm_wb.get("Sheets") or {}
    for sheet_name in crm_wb.get("SheetNames") or []:
        aoa = sheets.get(sheet_name) or []
        if not aoa:
            continue
        hdr_idx, part_col, desc_col, row_type_col, wk_cols = find_crm_header_and_cols(aoa)
        if hdr_idx is None or not wk_cols:
            continue

        line_name = sheet_name.strip()
        current_part = ""
        current_desc = ""
        for r_idx in range(hdr_idx + 1, len(aoa)):
            row = aoa[r_idx] or []
            p_clean = (
                clean_part_no(row[part_col])
                if part_col is not None and part_col < len(row)
                else ""
            )
            d_clean = (
                re.sub(r"\s+", " ", str(row[desc_col])).strip()
                if desc_col is not None and desc_col < len(row) and row[desc_col] is not None
                else ""
            )
            row_type = (
                str(row[row_type_col]).strip().lower()
                if row_type_col is not None and row_type_col < len(row) and row[row_type_col] is not None
                else ""
            )

            if p_clean:
                current_part = p_clean
                current_desc = d_clean
            if not current_part:
                continue

            if row_type_col is not None:
                if row_type != "plan":
                    continue
            else:
                if not any(v is not None and str(v).strip().lower() == "plan" for v in row):
                    continue

            base_wk_plans: Dict[int, float] = {}
            for w_num, c_idx in wk_cols.items():
                base_wk_plans[w_num] = to_float(row[c_idx]) if c_idx < len(row) else 0.0

            raw_crm_items.append(
                {
                    "line": line_name,
                    "part": current_part,
                    "desc": current_desc,
                    "base_wk_plans": base_wk_plans,
                }
            )

    part_grouped: Dict[str, Dict[str, Any]] = {}
    for item in raw_crm_items:
        p = item["part"]
        if p not in part_grouped:
            part_grouped[p] = {
                "line": item["line"],
                "part": p,
                "desc": item["desc"],
                "base_wk_plans": {w: 0.0 for w in all_weeks},
            }
        for w, val in item["base_wk_plans"].items():
            part_grouped[p]["base_wk_plans"][w] = (
                part_grouped[p]["base_wk_plans"].get(w, 0.0) + val
            )

    summary_rows: List[Dict[str, Any]] = []
    daily_crm_plan_map: Dict[str, float] = {}
    crm_part_meta_map: Dict[str, Any] = {}

    for p in sorted(part_grouped.keys()):
        rec = part_grouped[p]
        line = rec["line"]
        desc = rec["desc"]
        m_info = master_map.get(p) or {"Description": "", "Line": "", "Minifactory": ""}
        mf = m_info.get("Minifactory") or ""
        if not is_valid_mf(mf):
            mf = "Machining" if "machining" in line.lower() else (m_info.get("Minifactory") or line)

        u_price = float(price_map.get(p, 0.0))
        prev_delta = 0.0
        tot_base = 0.0
        tot_adj = 0.0
        tot_act = 0.0
        weeks_detail: Dict[str, Any] = {}

        for w_no in all_weeks:
            base_p = float(rec["base_wk_plans"].get(w_no, 0.0))
            carryover = 0.0 if (w_no == 1 or w_no > cutoff_week) else prev_delta
            adj_p = base_p + carryover
            act_q = float(actual_part_wk_map.get(f"{p}::{w_no}", 0.0))

            if w_no < cutoff_week:
                raw_delta: Optional[float] = adj_p - act_q
                prev_delta = raw_delta
            elif w_no == cutoff_week:
                raw_delta = adj_p - act_q
                prev_delta = 0.0
            else:
                raw_delta = None
                prev_delta = 0.0

            tot_base += base_p
            tot_adj += adj_p
            if w_no <= cutoff_week:
                tot_act += act_q

            weeks_detail[str(w_no)] = {
                "base": num_round(base_p, 2),
                "carryover": num_round(carryover, 2),
                "adj": num_round(adj_p, 2),
                "act": num_round(act_q, 2) if w_no <= cutoff_week else None,
                "delta": num_round(raw_delta, 2) if raw_delta is not None else None,
            }

            wk_days = [c for c in cal_records if c["week_no"] == w_no]
            n_work = wk_working_days.get(w_no, 0)
            daily_target = (adj_p / n_work) if n_work > 0 else 0.0
            for d_row in wk_days:
                d_plan = daily_target if d_row["is_working"] == 1 else 0.0
                dk = f"{d_row['date']}::{p}"
                daily_crm_plan_map[dk] = daily_crm_plan_map.get(dk, 0.0) + d_plan

        crm_part_meta_map[p] = {
            "line": line,
            "mf": mf,
            "desc": desc,
            "tot_base_plan": num_round(tot_base, 2),
            "tot_adj_plan": num_round(tot_adj, 2),
        }

        summary_rows.append(
            {
                "line": line,
                "mf": mf,
                "part": p,
                "desc": desc,
                "unit_price": num_round(u_price, 4),
                "weeks": weeks_detail,
                "tot_base": num_round(tot_base, 2),
                "tot_adj": num_round(tot_adj, 2),
                "tot_adj_val": num_round(tot_adj * u_price, 2),
                "tot_act": num_round(tot_act, 2),
                "tot_act_val": num_round(tot_act * u_price, 2),
                "tot_delta": num_round(tot_adj - tot_act, 2),
            }
        )

    return {
        "available": len(summary_rows) > 0,
        "cutoff_date": default_cutoff_iso,
        "cutoff_week": cutoff_week,
        "weeks": [
            {
                "week_no": w,
                "label": f"WK{w:02d}",
                "range": wk_date_ranges.get(w, ""),
                "working_days": wk_working_days.get(w, 0),
            }
            for w in all_weeks
        ],
        "lines": sorted({r["line"] for r in summary_rows}),
        "rows": summary_rows,
        "daily_plan_map": daily_crm_plan_map,
        "part_meta_map": crm_part_meta_map,
    }


# ============================================================================
# MANPOWER PLANNING, ATTENDANCE & ABSENTEEISM ENGINE
# ============================================================================
def mp_strict_folder_unit(folder_name: str, file_name: str = "") -> str:
    comb = f"{folder_name} {file_name}".upper()
    if "MACHINING" in comb or "M/C" in comb or re.search(r"\bMC\b", comb):
        return "Machining"
    if (
        "MF1" in comb
        or re.search(r"\bM1\b", comb)
        or "MINI FACTORY 1" in comb
        or "MINIFACTORY 1" in comb
    ):
        return "MF1"
    if (
        "MF2" in comb
        or re.search(r"\bM2\b", comb)
        or "MINI FACTORY 2" in comb
        or "MINIFACTORY 2" in comb
    ):
        return "MF2"
    if (
        "MF3" in comb
        or re.search(r"\bM3\b", comb)
        or "MINI FACTORY 3" in comb
        or "MINIFACTORY 3" in comb
    ):
        return "MF3"
    f_clean = folder_name.strip()
    return f_clean if (f_clean and f_clean.lower() != "manpower data") else "MF1"


def mp_parse_code(raw_val: Any) -> Optional[Dict[str, str]]:
    if raw_val is None or isinstance(raw_val, bool):
        return None
    s = str(raw_val).strip().upper()
    if not s or s in {"NAN", "NONE", "NAT", "-", ""}:
        return None
    if s.endswith(".0"):
        s = s[:-2]

    if s in {"OFF", "WO", "WEEK OFF", "WEEKLY OFF", "HOLIDAY", "H"}:
        return {"status": "OFF", "shift": "OFF", "raw": s}
    if s in {"1", "S1", "SHIFT 1", "SHIFT A"}:
        return {"status": "PRESENT", "shift": "Shift A (1st)", "raw": s}
    if s in {"2", "S2", "SHIFT 2", "SHIFT B"}:
        return {"status": "PRESENT", "shift": "Shift B (2nd)", "raw": s}
    if s in {"3", "S3", "SHIFT 3", "SHIFT C"}:
        return {"status": "PRESENT", "shift": "Shift C (3rd)", "raw": s}
    if s in {"P", "PRESENT", "G", "GEN", "GENERAL"}:
        return {"status": "PRESENT", "shift": "General", "raw": s}

    if s in {"A1", "AB1"}:
        return {"status": "ABSENT", "shift": "Shift A (1st)", "raw": s}
    if s in {"A2", "AB2"}:
        return {"status": "ABSENT", "shift": "Shift B (2nd)", "raw": s}
    if s in {"A3", "AB3"}:
        return {"status": "ABSENT", "shift": "Shift C (3rd)", "raw": s}
    if s in {"A", "AB", "ABS", "ABSENT", "UA"}:
        return {"status": "ABSENT", "shift": "General", "raw": s}

    if s in {"L1", "PL1", "CL1", "SL1"}:
        return {"status": "LEAVE", "shift": "Shift A (1st)", "raw": s}
    if s in {"L2", "PL2", "CL2", "SL2"}:
        return {"status": "LEAVE", "shift": "Shift B (2nd)", "raw": s}
    if s in {"L3", "PL3", "CL3", "SL3"}:
        return {"status": "LEAVE", "shift": "Shift C (3rd)", "raw": s}
    if s in {"L", "PL", "CL", "SL", "CO", "COMP-OFF", "COMPOFF", "LEAVE", "EL", "ML"}:
        return {"status": "LEAVE", "shift": "General", "raw": s}
    return None


def load_manpower_requirement_daily(
    req_wb: Optional[Dict[str, Any]],
) -> Dict[str, Dict[str, Any]]:
    result: Dict[str, Dict[str, Any]] = {}
    if not req_wb:
        return result

    month_names_map = {
        "jan": "01",
        "feb": "02",
        "mar": "03",
        "apr": "04",
        "may": "05",
        "jun": "06",
        "jul": "07",
        "aug": "08",
        "sep": "09",
        "oct": "10",
        "nov": "11",
        "dec": "12",
    }
    sheets = req_wb.get("Sheets") or {}
    for sh in req_wb.get("SheetNames") or []:
        aoa = sheets.get(sh) or []
        if not aoa:
            continue
        hdr_row: Optional[int] = None
        col_to_months: Dict[int, Tuple[str, str]] = {}

        for ri in range(min(12, len(aoa))):
            found_cols: Dict[int, Tuple[str, str]] = {}
            row_arr = aoa[ri] or []
            for ci, val in enumerate(row_arr):
                if val is None:
                    continue
                s = str(val).strip()
                low = s.lower()
                # Also handle ISO date strings if Excel parsed "Dec 2026" as "2026-12-01"
                iso_cand = parse_excel_date_to_iso(s)
                if iso_cand and len(iso_cand) >= 7 and re.match(r"^\d{4}-\d{2}-\d{2}$", s):
                    m_num = iso_cand[5:7]
                    ym_exact = iso_cand[:7]
                    found_cols[ci] = (m_num, ym_exact)
                    continue
                m_abbr = low[:3]
                if m_abbr in month_names_map and not low.startswith("mon"):
                    yr_match = re.search(r"(20\d{2})", low)
                    ym_exact = f"{yr_match.group(1)}-{month_names_map[m_abbr]}" if yr_match else ""
                    found_cols[ci] = (month_names_map[m_abbr], ym_exact)
            if found_cols:
                hdr_row = ri
                col_to_months = found_cols
                break
        if hdr_row is None:
            continue

        for ri in range(hdr_row + 1, len(aoa)):
            row_arr = aoa[ri] or []
            lbl = ""
            for ci in range(min(3, len(row_arr))):
                if row_arr[ci] is not None and str(row_arr[ci]).strip():
                    lbl = str(row_arr[ci]).strip()
                    break
            if not lbl or lbl.lower() in {
                "no of days",
                "no. of days",
                "shared",
                "dps",
                "total",
                "requirement",
                "month",
                "mini factory",
            }:
                continue
            u_name = mp_strict_folder_unit("", lbl)
            for ci, (m_num, ym_exact) in col_to_months.items():
                v_num = to_float(row_arr[ci]) if ci < len(row_arr) else 0.0
                if v_num > 0:
                    v_clean = num_round(v_num, 2)
                    result.setdefault(f"M_{m_num}", {})[u_name] = v_clean
                    if ym_exact:
                        result.setdefault(ym_exact, {})[u_name] = v_clean
    return result


def build_manpower_payload(
    bundle: WorkbookBundle,
    mp_actions_map: Dict[str, Dict[str, str]],
    default_cutoff_iso: str = "",
    folder_label: str = "/Input/Manpower Data",
) -> Dict[str, Any]:
    cal_work_days_by_ym: Dict[str, int] = {}
    cal_wb = bundle.singletons.get("calendar")
    if cal_wb:
        try:
            cal_recs, _ = load_calendar_records(cal_wb)
            for c in cal_recs:
                d_str = c.get("date") or ""
                if len(d_str) < 7:
                    continue
                ym = d_str[:7]
                cal_work_days_by_ym[ym] = cal_work_days_by_ym.get(ym, 0) + (
                    1 if c.get("is_working") else 0
                )
        except Exception:
            pass

    if not bundle.attendance_files:
        return {
            "available": False,
            "folder_path": folder_label,
            "cutoff_date": default_cutoff_iso,
            "default_year": "",
            "default_month": "",
            "years": [],
            "months": [],
            "units": [],
            "shifts": [],
            "categories": [],
            "dates": [],
            "records": [],
            "employees": [],
            "requirements_by_month": load_manpower_requirement_daily(
                bundle.singletons.get("manpower_req")
            ),
            "working_days_by_month": cal_work_days_by_ym,
        }

    daily_events: List[Dict[str, Any]] = []
    emp_profiles: Dict[str, Dict[str, Any]] = {}

    for folder_lbl, fn, wb_dict in bundle.attendance_files:
        unit_name = mp_strict_folder_unit(folder_lbl, fn)
        sheets = wb_dict.get("Sheets") or {}
        for sh in wb_dict.get("SheetNames") or []:
            aoa = sheets.get(sh) or []
            if not aoa:
                continue

            hdr_idx: Optional[int] = None
            for ri in range(min(15, len(aoa))):
                vals = [
                    re.sub(r"\s+", " ", str(v)).strip().lower()
                    for v in (aoa[ri] or [])
                    if v is not None
                ]
                has_emp = any(
                    any(k in x for k in ("emp", "s.no", "sr", "manpower", "name")) for x in vals
                )
                has_dt = any(
                    any(k in x for k in ("202", "dec", "nov", "-26")) for x in vals
                )
                if has_emp and has_dt:
                    hdr_idx = ri
                    break
            if hdr_idx is None:
                continue

            headers, rows = aoa_to_objects(aoa, hdr_idx)
            c_emp = find_col(
                headers, ["Emp. No.", "Emp No", "Emp. No", "Employee No", "Emp Code", "ID"]
            )
            c_cat = find_col(
                headers, ["Category", "Emp Category", "Type", "Designation", "Grade", "Roll"]
            )
            c_name = find_col(headers, ["Employee Name", "Manpower List", "Name"]) or (
                headers[2] if len(headers) > 2 else None
            )

            date_cols: List[Dict[str, str]] = []
            for col in headers:
                d_iso = parse_excel_date_to_iso(col)
                if d_iso and int(d_iso[:4]) >= 2020:
                    date_cols.append(
                        {
                            "origCol": col,
                            "dIso": d_iso,
                            "dShort": format_iso_to_short(d_iso, True),
                            "dWd": get_iso_weekday(d_iso),
                            "dYr": d_iso[:4],
                            "dYm": d_iso[:7],
                        }
                    )
            if not date_cols:
                continue

            for idx_r, r in enumerate(rows):
                emp_no = (
                    re.sub(r"\.0$", "", str(r.get(c_emp)).strip())
                    if (c_emp and r.get(c_emp) is not None)
                    else f"{unit_name}_{idx_r + 1}"
                )
                emp_name = (
                    str(r.get(c_name)).strip() if (c_name and r.get(c_name) is not None) else ""
                )
                if not emp_name or emp_name.lower() in {
                    "nan",
                    "none",
                    "total",
                    "sub total",
                    "subtotal",
                    "grand total",
                }:
                    continue
                if emp_no.lower() in {"total", "s.no", "emp. no."}:
                    continue

                emp_cat = (
                    clean_str(r.get(c_cat))
                    if (c_cat and r.get(c_cat) is not None and clean_str(r.get(c_cat)))
                    else "On-Roll"
                )
                emp_uid = f"{unit_name}::{emp_no}"
                if emp_uid not in emp_profiles:
                    emp_profiles[emp_uid] = {
                        "uid": emp_uid,
                        "unit": unit_name,
                        "emp_no": emp_no,
                        "name": emp_name,
                        "category": emp_cat,
                        "timeline": {},
                    }

                for dc in date_cols:
                    parsed_cell = mp_parse_code(r.get(dc["origCol"]))
                    if not parsed_cell:
                        continue
                    d_iso = dc["dIso"]
                    emp_profiles[emp_uid]["timeline"][d_iso] = {
                        "date": d_iso,
                        "short": dc["dShort"],
                        "weekday": dc["dWd"],
                        "year": dc["dYr"],
                        "month": dc["dYm"],
                        "status": parsed_cell["status"],
                        "shift": parsed_cell["shift"],
                        "raw": parsed_cell["raw"],
                    }
                    daily_events.append(
                        {
                            "date": d_iso,
                            "short": dc["dShort"],
                            "weekday": dc["dWd"],
                            "year": dc["dYr"],
                            "month": dc["dYm"],
                            "unit": unit_name,
                            "emp_no": emp_no,
                            "name": emp_name,
                            "category": emp_cat,
                            "shift": parsed_cell["shift"],
                            "status": parsed_cell["status"],
                            "raw": parsed_cell["raw"],
                        }
                    )

    all_dates_meta: Dict[str, Dict[str, str]] = {}
    for ev in daily_events:
        if ev["date"] not in all_dates_meta:
            all_dates_meta[ev["date"]] = {
                "date": ev["date"],
                "short": ev["short"],
                "weekday": ev["weekday"],
                "year": ev["year"],
                "month": ev["month"],
            }
    sorted_dates = [all_dates_meta[d] for d in sorted(all_dates_meta.keys())]
    years_avail = sorted({d["year"] for d in sorted_dates})
    months_avail = sorted({d["month"] for d in sorted_dates})

    employee_list: List[Dict[str, Any]] = []
    for prof in sorted(emp_profiles.values(), key=lambda x: (x["unit"], x["emp_no"])):
        tl = prof["timeline"]
        ordered_days = [tl[d["date"]] for d in sorted_dates if d["date"] in tl]
        present_d = sum(1 for x in ordered_days if x["status"] == "PRESENT")
        leave_d = sum(1 for x in ordered_days if x["status"] == "LEAVE")
        absent_d = sum(1 for x in ordered_days if x["status"] == "ABSENT")
        off_d = sum(1 for x in ordered_days if x["status"] == "OFF")

        max_consec_abs = 0
        cur_streak = 0
        absent_dates_list: List[str] = []
        shift_counts: Dict[str, int] = {}

        for x in ordered_days:
            if x["shift"] != "OFF":
                shift_counts[x["shift"]] = shift_counts.get(x["shift"], 0) + 1
            if x["status"] == "ABSENT":
                cur_streak += 1
                max_consec_abs = max(max_consec_abs, cur_streak)
                absent_dates_list.append(f"{x['short']} ({x['raw']})")
            elif x["status"] != "OFF":
                cur_streak = 0

        primary_shift = (
            sorted(shift_counts.keys(), key=lambda k: -shift_counts[k])[0]
            if shift_counts
            else "General"
        )
        is_chronic = max_consec_abs >= 3 or absent_d >= 3
        saved_act = mp_actions_map.get(prof["uid"]) or {"hr_status": "", "supervisor_action": ""}

        employee_list.append(
            {
                "uid": prof["uid"],
                "unit": prof["unit"],
                "emp_no": prof["emp_no"],
                "name": prof["name"],
                "category": prof["category"],
                "primary_shift": primary_shift,
                "present_days": present_d,
                "leave_days": leave_d,
                "absent_days": absent_d,
                "off_days": off_d,
                "max_consec_absent": max_consec_abs,
                "is_chronic": is_chronic,
                "absent_dates": ", ".join(absent_dates_list) if absent_dates_list else "--",
                "hr_status": saved_act.get("hr_status", ""),
                "supervisor_action": saved_act.get("supervisor_action", ""),
            }
        )

    req_by_month = load_manpower_requirement_daily(bundle.singletons.get("manpower_req"))
    units = sorted({r["unit"] for r in daily_events})
    shifts = [
        s
        for s in ["Shift A (1st)", "Shift B (2nd)", "Shift C (3rd)", "General"]
        if any(r["shift"] == s for r in daily_events)
    ]
    categories = sorted({r["category"] for r in daily_events})

    return {
        "available": len(daily_events) > 0,
        "folder_path": folder_label,
        "cutoff_date": sorted_dates[-1]["date"] if sorted_dates else default_cutoff_iso,
        "default_year": years_avail[-1] if years_avail else "",
        "default_month": months_avail[-1] if months_avail else "",
        "years": years_avail,
        "months": months_avail,
        "units": units,
        "shifts": shifts,
        "categories": categories,
        "dates": sorted_dates,
        "records": daily_events,
        "employees": employee_list,
        "requirements_by_month": req_by_month,
        "working_days_by_month": cal_work_days_by_ym,
    }


# ============================================================================
# UNIFIED BUILD_STRICT_DATA() ENGINE (with commit 7056945 parity)
# ============================================================================
def build_strict_data(
    bundle: WorkbookBundle,
    deviations: Sequence[Dict[str, Any]],
    callouts: Sequence[Dict[str, Any]],
    mp_actions_map: Dict[str, Dict[str, str]],
    period_ym: str = "",
    period_label: str = "",
    input_dir_label: str = "/Input",
    default_fallback_date: str = "",
    merged_plan_rows: Optional[List[Dict[str, Any]]] = None,
    team_leader_actuals: Sequence[Dict[str, Any]] = (),
    workflow_audit_log: Sequence[Dict[str, Any]] = (),
) -> Dict[str, Any]:
    required_slots = [
        ("prod_plan", "Production Plan.xlsx"),
        ("demand", "Demand.xlsx"),
        ("mb51", "Mb51.xlsx"),
        ("price", "Price.xlsx"),
    ]
    missing_required = [label for slot, label in required_slots if slot not in bundle.singletons]
    cal_wb = bundle.singletons.get("calendar")
    rmpm_wb = bundle.singletons.get("rmpm")
    mb52_wb = bundle.singletons.get("mb52")

    cal_records, total_working_days = load_calendar_records(cal_wb) if cal_wb else ([], 0)
    filtered_deviations = [d for d in deviations if is_valid_mf(d.get("Mini Factory"))]

    # Match updated code/server/engine.ts empty/partial period return when core 4 aren't all uploaded yet
    if missing_required:
        fallback_date = cal_records[0]["date"] if cal_records else default_fallback_date
        manpower_payload = build_manpower_payload(
            bundle,
            mp_actions_map=mp_actions_map,
            default_cutoff_iso=fallback_date,
            folder_label=f"{input_dir_label.rstrip('/')}/Manpower Data",
        )
        rmpm_payload = build_critical_rmpm_payload(rmpm_wb, mb52_wb, [], fallback_date)
        plan_wb_early = bundle.singletons.get("prod_plan")
        early_plan_rows = (
            list(merged_plan_rows)
            if merged_plan_rows is not None
            else (read_all_production_plan_sheets(plan_wb_early) if plan_wb_early else [])
        )
        return {
            "meta": {
                "period_ym": period_ym,
                "period_label": period_label,
                "input_dir": input_dir_label,
                "default_ref_date": fallback_date,
                "server_today": get_plant_today_iso(),
                "total_working_days": total_working_days,
                "minifactories": [],
                "calendar": cal_records,
                "has_crm_rollover": False,
                "has_data": bool(
                    rmpm_payload["available"]
                    or manpower_payload["available"]
                    or early_plan_rows
                    or team_leader_actuals
                ),
                "missing_files": missing_required,
                "missing_required_files": missing_required,
            },
            "products": [],
            "daily_events": [],
            "daily_reconciliation": [],
            "deviations": filtered_deviations,
            "callouts": list(callouts),
            "manpower_actions": mp_actions_map,
            "planner_rows": early_plan_rows,
            "team_leader_actuals": list(team_leader_actuals),
            "workflow_audit_log": list(workflow_audit_log),
            "rmpm": rmpm_payload,
            "crm": {
                "available": False,
                "cutoff_date": fallback_date,
                "cutoff_week": 1,
                "weeks": [],
                "lines": [],
                "rows": [],
            },
            "daily_exec": {
                "cutoff_date": fallback_date,
                "lines": [],
                "part_daily": [],
                "weekly": [],
                "week_parts": [],
                "crm_daily_act": [],
                "calendar_weeks": [],
            },
            "manpower": manpower_payload,
            "missing_price_exceptions": [],
        }

    plan_wb = bundle.singletons.get("prod_plan")
    demand_wb = bundle.singletons.get("demand")
    mb51_wb = bundle.singletons.get("mb51")
    price_wb = bundle.singletons.get("price")
    master_wb = bundle.singletons.get("master")
    crm_wb = bundle.singletons.get("crm")

    # A. Price.xlsx & Master.xlsx
    price_map: Dict[str, float] = {}
    price_desc_map: Dict[str, str] = {}
    if price_wb:
        p_headers, p_rows = aoa_to_objects(_first_sheet_aoa(price_wb), 0)
        c_p_part = find_col(
            p_headers,
            ["Part #", "Part Number", "Material Number", "Material", "Product Number"],
            True,
            "Price.xlsx",
        )
        c_p_val = find_col(
            p_headers,
            ["Sales price / Unit", "Sales price", "Unit Price", "Price", "Rate"],
            True,
            "Price.xlsx",
        )
        c_p_name = find_col(p_headers, ["Product name", "Description", "Products"])
        assert c_p_part and c_p_val
        for r in p_rows:
            p = clean_part_no(r.get(c_p_part))
            v = to_float(r.get(c_p_val))
            if p:
                if v > 0:
                    price_map[p] = v
                if c_p_name and p not in price_desc_map:
                    nm = clean_str(r.get(c_p_name))
                    if nm:
                        price_desc_map[p] = nm

    master_map: Dict[str, Dict[str, str]] = {}
    if master_wb:
        m_headers, m_rows = aoa_to_objects(_first_sheet_aoa(master_wb), 0)
        c_m_part = find_col(
            m_headers, ["Part #", "Part Number", "Material Number", "Material", "Product Number"]
        )
        c_m_desc = find_col(m_headers, ["Description", "Material Description", "Product Name"])
        c_m_line = find_col(m_headers, ["Line", "Production Line"])
        c_m_mf = find_col(m_headers, ["Minifactory", "Mini Factory", "MF"])
        if c_m_part:
            for r in m_rows:
                p = clean_part_no(r.get(c_m_part))
                if p:
                    raw_mf = clean_str(r.get(c_m_mf)) if c_m_mf else ""
                    master_map[p] = {
                        "Description": clean_str(r.get(c_m_desc)) if c_m_desc else "",
                        "Line": clean_str(r.get(c_m_line)) if c_m_line else "",
                        "Minifactory": raw_mf if is_valid_mf(raw_mf) else "",
                    }

    # C. MB51.xlsx
    mb51_rows = load_mb51_records(mb51_wb) if mb51_wb else []
    mb51_desc_map: Dict[str, str] = {}
    for m in mb51_rows:
        if m["desc"] and m["part"] not in mb51_desc_map:
            mb51_desc_map[m["part"]] = m["desc"]

    # D. Demand.xlsx
    demand_month_map: Dict[str, float] = {}
    demand_desc_map: Dict[str, str] = {}
    demand_mf_map: Dict[str, str] = {}
    if demand_wb:
        d_headers, d_rows = read_excel_smart_header(demand_wb, ["Part", "Product", "Plan", "Target"])
        c_d_part = find_col(
            d_headers, ["Part #", "Part Number", "Material", "Product Number"], True, "Demand.xlsx"
        )
        assert c_d_part
        c_d_prod = find_col(d_headers, ["Products", "Product", "Description", "Product Name"])
        c_d_mf = find_col(d_headers, ["Mini Factory", "Minifactory", "MF"])
        c_d_plan = find_col(
            d_headers,
            [
                "Dec Production plan",
                "Nov Production plan",
                "Production plan",
                "Production Plan",
                "Monthly Plan",
                "Plan",
            ],
        )
        c_d_tgt = find_col(d_headers, ["Target 100%", "Target", "100% Target"])

        for r in d_rows:
            p = clean_part_no(r.get(c_d_part))
            if not p:
                continue
            pl_v = to_float(r.get(c_d_plan)) if c_d_plan else 0.0
            tg_v = to_float(r.get(c_d_tgt)) if c_d_tgt else 0.0
            eff_demand = pl_v if pl_v > 0 else tg_v
            if eff_demand > 0:
                demand_month_map[p] = demand_month_map.get(p, 0.0) + eff_demand
            if c_d_prod and p not in demand_desc_map:
                ds = clean_str(r.get(c_d_prod))
                if ds:
                    demand_desc_map[p] = ds
            if c_d_mf and p not in demand_mf_map:
                dmf = clean_str(r.get(c_d_mf))
                if is_valid_mf(dmf):
                    demand_mf_map[p] = dmf

    # E. Production Plan (Merged Production Plan.xlsx + Manual Planner Entries)
    plan_rows = (
        list(merged_plan_rows)
        if merged_plan_rows is not None
        else (read_all_production_plan_sheets(plan_wb) if plan_wb else [])
    )
    plan_part_map: Dict[str, Dict[str, Any]] = {}
    explicit_day_part_map: Dict[str, float] = {}
    for pr in plan_rows:
        part = pr["part"]
        if part not in plan_part_map:
            plan_part_map[part] = {
                "Mini_Factory": pr["mf"] if is_valid_mf(pr["mf"]) else "",
                "Product_Name": pr["name"] or "",
                "Line": pr["line"] or "",
                "Total_Plan_Sheet_Qty": 0.0,
            }
        else:
            if not plan_part_map[part]["Mini_Factory"] and is_valid_mf(pr["mf"]):
                plan_part_map[part]["Mini_Factory"] = pr["mf"]
            if not plan_part_map[part]["Product_Name"] and pr["name"]:
                plan_part_map[part]["Product_Name"] = pr["name"]
            if not plan_part_map[part]["Line"] and pr["line"]:
                plan_part_map[part]["Line"] = pr["line"]
        plan_part_map[part]["Total_Plan_Sheet_Qty"] += pr["plan_qty"]
        if pr["date"]:
            dk = f"{pr['date']}::{part}"
            explicit_day_part_map[dk] = explicit_day_part_map.get(dk, 0.0) + pr["plan_qty"]

    valid_mb51_dates = sorted({m["date"] for m in mb51_rows if m["date"]})
    default_ref_date = (
        valid_mb51_dates[-1]
        if valid_mb51_dates
        else (cal_records[0]["date"] if cal_records else default_fallback_date)
    )

    # E2. CRM Weekly Rollover Payload
    crm_full = build_crm_rollover_payload(
        crm_wb, cal_records, mb51_rows, master_map, price_map, default_ref_date
    )
    crm_daily_plan_map: Dict[str, float] = crm_full["daily_plan_map"]
    crm_part_meta_map: Dict[str, Any] = crm_full["part_meta_map"]

    # F. Product Catalog (Reference Sheet = Production Plan.xlsx + Machining parts)
    mb51_total_by_part: Dict[str, float] = {}
    for m in mb51_rows:
        mb51_total_by_part[m["part"]] = mb51_total_by_part.get(m["part"], 0.0) + m["qty"]

    mach_master_parts = [
        p
        for p, info in master_map.items()
        if "machining" in str(info.get("Minifactory") or "").lower()
    ]
    mach_crm_parts = [
        p
        for p, info in crm_part_meta_map.items()
        if "machining" in str(info.get("mf") or "").lower()
    ]

    candidate_parts = sorted(
        set(plan_part_map.keys()) | set(mach_master_parts) | set(mach_crm_parts)
    )

    product_catalog: List[Dict[str, Any]] = []
    valid_part_lookup: Dict[str, Dict[str, Any]] = {}
    missing_price_exceptions: List[Dict[str, Any]] = []

    for part_no in candidate_parts:
        p_info = plan_part_map.get(part_no) or {
            "Mini_Factory": "",
            "Product_Name": "",
            "Line": "",
            "Total_Plan_Sheet_Qty": 0.0,
        }
        c_info = crm_part_meta_map.get(part_no) or {}
        m_info = master_map.get(part_no) or {"Description": "", "Line": "", "Minifactory": ""}

        mf_candidate = (
            p_info["Mini_Factory"]
            or m_info["Minifactory"]
            or demand_mf_map.get(part_no, "")
            or c_info.get("mf", "")
            or ""
        )
        if not is_valid_mf(mf_candidate):
            continue
        mf = mf_candidate.strip()

        prod_name = (
            p_info["Product_Name"]
            or m_info["Description"]
            or price_desc_map.get(part_no)
            or demand_desc_map.get(part_no)
            or c_info.get("desc")
            or mb51_desc_map.get(part_no)
            or part_no
        )

        sheet_plan_q = float(p_info["Total_Plan_Sheet_Qty"] or 0.0)
        demand_q = float(demand_month_map.get(part_no, 0.0))
        tot_month_plan_q = demand_q if demand_q > 0 else sheet_plan_q
        tot_actual_q = float(mb51_total_by_part.get(part_no, 0.0))

        unit_price = float(price_map.get(part_no, 0.0))
        line_name = m_info["Line"] or c_info.get("line") or p_info["Line"] or mf

        if part_no not in price_map or unit_price <= 0:
            missing_price_exceptions.append(
                {
                    "mf": mf,
                    "line": line_name,
                    "part": part_no,
                    "name": prod_name,
                    "prod_plan_qty": num_round(sheet_plan_q, 2),
                    "demand_qty": num_round(demand_q, 2),
                    "actual_qty": num_round(tot_actual_q, 2),
                    "price_status": (
                        "Missing in Price.xlsx"
                        if part_no not in price_map
                        else "Zero / Invalid Rate (0.00)"
                    ),
                }
            )

        p_obj = {
            "key": f"PART::{mf}::{part_no}",
            "mf": mf,
            "line": line_name,
            "part": part_no,
            "name": prod_name,
            "unit_price": num_round(unit_price, 4),
            "tot_month_plan_q": num_round(tot_month_plan_q, 2),
            "tot_month_plan_v": num_round(tot_month_plan_q * unit_price, 2),
            "sheet_total_plan_q": num_round(sheet_plan_q, 2),
            "daily_act": {},
        }
        product_catalog.append(p_obj)
        valid_part_lookup[part_no] = p_obj

    # SAP MB51 day-level posted quantities (strictly separate from Team Leader shift entries)
    actual_day_part_map: Dict[str, float] = {}
    for m in mb51_rows:
        if not m["date"] or not m["part"]:
            continue
        dk = f"{m['date']}::{m['part']}"
        actual_day_part_map[dk] = actual_day_part_map.get(dk, 0.0) + m["qty"]
        if m["part"] in valid_part_lookup:
            d_act = valid_part_lookup[m["part"]]["daily_act"]
            d_act[m["date"]] = num_round(d_act.get(m["date"], 0.0) + m["qty"], 2)

    # Cumulate Team Leader shift entries (A + B + C) to Day level separately from SAP MB51
    tl_day_part_map: Dict[str, float] = {}
    recon_map: Dict[str, Dict[str, Any]] = {}

    def _get_recon_row(date: str, mf: str, line: str, part: str, name: str) -> Dict[str, Any]:
        rk = f"{date}::{normalize_mf_short(mf)}::{part}"
        if rk not in recon_map:
            recon_map[rk] = {
                "date": date,
                "mf": mf,
                "line": line or mf,
                "part": part,
                "name": name or part,
                "plan_a": 0.0,
                "plan_b": 0.0,
                "plan_c": 0.0,
                "day_plan_q": 0.0,
                "tl_a": 0.0,
                "tl_b": 0.0,
                "tl_c": 0.0,
                "tl_day_q": 0.0,
                "sap_mb51_q": 0.0,
                "sap_vs_tl_delta": 0.0,
                "effective_act_q": 0.0,
                "actual_source": "NONE",
                "is_unplanned": False,
            }
        return recon_map[rk]

    for pr in plan_rows:
        if not pr.get("date") or not pr.get("part") or not pr.get("mf"):
            continue
        rr = _get_recon_row(
            pr["date"], pr["mf"], pr.get("line") or pr["mf"], pr["part"], pr.get("name") or pr["part"]
        )
        rr["plan_a"] += float(pr.get("shift_a") or 0.0)
        rr["plan_b"] += float(pr.get("shift_b") or 0.0)
        rr["plan_c"] += float(pr.get("shift_c") or 0.0)
        rr["day_plan_q"] = rr["plan_a"] + rr["plan_b"] + rr["plan_c"]

    for tl in team_leader_actuals:
        if not tl.get("date") or not tl.get("part") or not tl.get("mf"):
            continue
        dk = f"{tl['date']}::{tl['part']}"
        q = float(tl.get("actual_qty") or 0.0)
        tl_day_part_map[dk] = tl_day_part_map.get(dk, 0.0) + q
        rr = _get_recon_row(
            tl["date"], tl["mf"], tl.get("line") or tl["mf"], tl["part"], tl.get("name") or tl["part"]
        )
        sh = str(tl.get("shift") or "").upper()
        if sh == "A":
            rr["tl_a"] += q
        elif sh == "B":
            rr["tl_b"] += q
        elif sh == "C":
            rr["tl_c"] += q
        rr["tl_day_q"] = rr["tl_a"] + rr["tl_b"] + rr["tl_c"]
        if tl.get("is_unplanned") or rr["day_plan_q"] <= 0:
            rr["is_unplanned"] = True

    for dk, mb_qty in actual_day_part_map.items():
        d_str, p_str = dk.split("::", 1)
        prod = valid_part_lookup.get(p_str)
        if not prod:
            continue
        rr = _get_recon_row(
            d_str, prod["mf"], prod.get("line") or prod["mf"], p_str, prod.get("name") or p_str
        )
        rr["sap_mb51_q"] = num_round(mb_qty, 2)

    daily_reconciliation: List[Dict[str, Any]] = []
    for rr in recon_map.values():
        dk = f"{rr['date']}::{rr['part']}"
        mb_qty = num_round(float(actual_day_part_map.get(dk, rr["sap_mb51_q"] or 0.0)), 2)
        rr["sap_mb51_q"] = mb_qty
        rr["tl_day_q"] = num_round(rr["tl_day_q"], 2)
        rr["sap_vs_tl_delta"] = num_round(mb_qty - rr["tl_day_q"], 2)
        if mb_qty > 0:
            rr["effective_act_q"] = mb_qty
            rr["actual_source"] = "SAP_MB51"
        elif rr["tl_day_q"] > 0:
            rr["effective_act_q"] = rr["tl_day_q"]
            rr["actual_source"] = "TL_PENDING_SAP"
        else:
            rr["effective_act_q"] = 0.0
            rr["actual_source"] = "NONE"
        daily_reconciliation.append(rr)

    daily_reconciliation.sort(key=lambda r: (r["date"], ""), reverse=True)
    daily_reconciliation.sort(key=lambda r: (r["mf"], r["part"]))
    daily_reconciliation.sort(key=lambda r: r["date"], reverse=True)

    active_dp_keys = sorted(
        {
            *(k for k in explicit_day_part_map.keys() if k.split("::")[1] in valid_part_lookup),
            *(k for k in crm_daily_plan_map.keys() if k.split("::")[1] in valid_part_lookup),
            *(k for k in actual_day_part_map.keys() if k.split("::")[1] in valid_part_lookup),
            *(k for k in tl_day_part_map.keys() if k.split("::")[1] in valid_part_lookup),
        }
    )

    daily_part_events: List[Dict[str, Any]] = []
    for dk in active_dp_keys:
        d_str, p_str = dk.split("::", 1)
        sh_q = float(explicit_day_part_map.get(dk, 0.0))
        crm_q = float(crm_daily_plan_map.get(dk, 0.0))
        sap_q = num_round(float(actual_day_part_map.get(dk, 0.0)), 2)
        tl_q = num_round(float(tl_day_part_map.get(dk, 0.0)), 2)
        effective_act_q = sap_q if sap_q > 0 else tl_q
        daily_part_events.append(
            {
                "date": d_str,
                "part": p_str,
                "plan_q": num_round(sh_q, 2),
                "sheet_plan_q": num_round(sh_q, 2),
                "crm_plan_q": num_round(crm_q, 2),
                "act_q": effective_act_q,
                "sap_mb51_q": sap_q,
                "tl_day_q": tl_q,
                "sap_vs_tl_delta": num_round(sap_q - tl_q, 2),
                "actual_source": "SAP_MB51" if sap_q > 0 else ("TL_PENDING_SAP" if tl_q > 0 else "NONE"),
            }
        )

    # Week parts for DEU Gantt
    week_part_rows: List[Dict[str, Any]] = []
    weekly_summary: List[Dict[str, Any]] = []
    for w_meta in crm_full["weeks"]:
        w_no = w_meta["week_no"]
        w_base_q = w_roll_q = w_adj_q = w_act_q = 0.0
        w_base_v = w_roll_v = w_adj_v = w_act_v = 0.0

        for r in crm_full["rows"]:
            wd = r["weeks"].get(str(w_no)) or {"base": 0, "carryover": 0, "adj": 0, "act": 0}
            mf_short = normalize_mf_short(r["mf"])
            pr = 0.0 if mf_short == "M/C" else float(r["unit_price"] or 0.0)
            bq = float(wd.get("base") or 0.0)
            rq = float(wd.get("carryover") or 0.0)
            pq = float(wd.get("adj") or 0.0)
            aq = float(wd.get("act") or 0.0)

            w_base_q += bq
            w_roll_q += rq
            w_adj_q += pq
            w_act_q += aq
            w_base_v += bq * pr
            w_roll_v += rq * pr
            w_adj_v += pq * pr
            w_act_v += aq * pr

            week_part_rows.append(
                {
                    "week_no": w_no,
                    "label": f"WK{w_no}",
                    "range": w_meta["range"],
                    "mf": mf_short,
                    "line": r["line"],
                    "part": r["part"],
                    "base_q": num_round(bq, 2),
                    "rollover_q": num_round(rq, 2),
                    "plan_q": num_round(pq, 2),
                    "act_q": num_round(aq, 2),
                    "base_v": num_round(bq * pr, 2),
                    "rollover_v": num_round(rq * pr, 2),
                    "plan_v": num_round(pq * pr, 2),
                    "act_v": num_round(aq * pr, 2),
                }
            )

        weekly_summary.append(
            {
                "week_no": w_no,
                "label": f"WK{w_no}",
                "range": w_meta["range"],
                "base_q": num_round(w_base_q, 2),
                "rollover_q": num_round(w_roll_q, 2),
                "plan_q": num_round(w_adj_q, 2),
                "act_q": num_round(w_act_q, 2),
                "base_v": num_round(w_base_v, 2),
                "rollover_v": num_round(w_roll_v, 2),
                "plan_v": num_round(w_adj_v, 2),
                "act_v": num_round(w_act_v, 2),
                "pva_q_pct": num_round((w_act_q / w_adj_q) * 100.0, 1) if w_adj_q > 0 else 0,
                "pva_v_pct": num_round((w_act_v / w_adj_v) * 100.0, 1) if w_adj_v > 0 else 0,
            }
        )

    # Machining (M/C) daily Prorata CRM Plan across working days in Calendar.xlsx
    mc_prorata_day_part_map: Dict[str, float] = {}
    working_cal_dates = [c["date"] for c in cal_records if int(c["is_working"]) == 1]
    tot_cal_work_days = max(1, len(working_cal_dates))
    if week_part_rows and working_cal_dates:
        mc_part_crm_tot: Dict[str, float] = {}
        for wp in week_part_rows:
            if wp["mf"] == "M/C":
                pt_id = str(wp["part"])
                mc_part_crm_tot[pt_id] = mc_part_crm_tot.get(pt_id, 0.0) + float(
                    wp["base_q"] or 0.0
                )
        for pt_id, tot_crm_q in mc_part_crm_tot.items():
            if tot_crm_q <= 0:
                continue
            daily_prorata_q = tot_crm_q / tot_cal_work_days
            for d_iso in working_cal_dates:
                dk = f"{d_iso}::{pt_id}"
                mc_prorata_day_part_map[dk] = (
                    mc_prorata_day_part_map.get(dk, 0.0) + daily_prorata_q
                )

    part_daily_records: List[Dict[str, Any]] = []
    all_daily_dates = sorted(
        {
            *(p["date"] for p in plan_rows if p["date"]),
            *(m["date"] for m in mb51_rows if m["date"]),
            *working_cal_dates,
        }
    )

    for d_iso in all_daily_dates:
        d_short = format_iso_to_short(d_iso, True)
        for p_obj in product_catalog:
            dk = f"{d_iso}::{p_obj['part']}"
            mf_short = normalize_mf_short(p_obj["mf"])
            is_mach = mf_short == "M/C"
            p_q = float(explicit_day_part_map.get(dk, 0.0)) + (
                float(mc_prorata_day_part_map.get(dk, 0.0)) if is_mach else 0.0
            )
            a_q = float(actual_day_part_map.get(dk, 0.0))
            if p_q == 0 and a_q == 0:
                continue
            pr = 0.0 if is_mach else float(p_obj["unit_price"])
            part_daily_records.append(
                {
                    "date": d_iso,
                    "short": d_short,
                    "mf": mf_short,
                    "line": p_obj["line"],
                    "part": p_obj["part"],
                    "name": p_obj["name"],
                    "price": p_obj["unit_price"],
                    "plan_q": num_round(p_q, 2),
                    "act_q": num_round(a_q, 2),
                    "plan_v": num_round(p_q * pr, 2),
                    "act_v": num_round(a_q * pr, 2),
                }
            )

    # Part-date MB51 actuals for CRM Weekly Gantt dynamic cutoff till selectedDate
    date_to_week_map: Dict[str, int] = {}
    calendar_weeks_rows: List[Dict[str, Any]] = []
    for c in cal_records:
        d_str = c.get("date") or ""
        day_num = int(d_str.split("-")[2]) if len(d_str.split("-")) >= 3 else 1
        w_no = int(c["week_no"]) if int(c["week_no"]) > 0 else (((day_num - 1) // 7) + 1)
        date_to_week_map[d_str] = w_no
        calendar_weeks_rows.append(
            {
                "date": d_str,
                "short": c.get("short_date") or format_iso_to_short(d_str, True),
                "day_num": day_num,
                "week_no": w_no,
                "is_working": int(c["is_working"]),
            }
        )

    crm_daily_act_agg: Dict[str, Dict[str, Any]] = {}
    for m in mb51_rows:
        if not m["date"] or not m["part"]:
            continue
        day_num = int(m["date"].split("-")[2]) if len(m["date"].split("-")) >= 3 else 1
        w_no = date_to_week_map.get(m["date"]) or (((day_num - 1) // 7) + 1)
        k = f"{m['date']}::{w_no}::{m['part']}"
        if k not in crm_daily_act_agg:
            crm_daily_act_agg[k] = {
                "date": m["date"],
                "week_no": w_no,
                "part": m["part"],
                "act_q": 0.0,
            }
        crm_daily_act_agg[k]["act_q"] += m["qty"]

    crm_daily_act_records = [
        {**rec, "act_q": num_round(rec["act_q"], 2)} for rec in crm_daily_act_agg.values()
    ]

    minifactories = sorted({p["mf"] for p in product_catalog if is_valid_mf(p["mf"])})
    rmpm_payload = build_critical_rmpm_payload(rmpm_wb, mb52_wb, mb51_rows, default_ref_date)
    manpower_payload = build_manpower_payload(
        bundle,
        mp_actions_map=mp_actions_map,
        default_cutoff_iso=default_ref_date,
        folder_label=f"{input_dir_label.rstrip('/')}/Manpower Data",
    )

    all_lines = sorted(
        {
            *(p["line"] for p in product_catalog if p["line"]),
            *(w["line"] for w in week_part_rows if w["line"]),
        }
    )

    return {
        "meta": {
            "period_ym": period_ym,
            "period_label": period_label,
            "input_dir": input_dir_label,
            "default_ref_date": default_ref_date,
            "server_today": get_plant_today_iso(),
            "total_working_days": total_working_days,
            "minifactories": minifactories,
            "calendar": cal_records,
            "has_crm_rollover": bool(crm_full["available"]),
            "has_data": bool(
                product_catalog
                or rmpm_payload["available"]
                or manpower_payload["available"]
                or plan_rows
                or team_leader_actuals
            ),
            "missing_files": [],
            "missing_required_files": [],
        },
        "products": product_catalog,
        "daily_events": daily_part_events,
        "daily_reconciliation": daily_reconciliation,
        "deviations": filtered_deviations,
        "callouts": list(callouts),
        "manpower_actions": mp_actions_map,
        "planner_rows": plan_rows,
        "team_leader_actuals": list(team_leader_actuals),
        "workflow_audit_log": list(workflow_audit_log),
        "rmpm": rmpm_payload,
        "crm": {
            "available": crm_full["available"],
            "cutoff_date": crm_full["cutoff_date"],
            "cutoff_week": crm_full["cutoff_week"],
            "weeks": crm_full["weeks"],
            "lines": crm_full["lines"],
            "rows": crm_full["rows"],
        },
        "daily_exec": {
            "cutoff_date": default_ref_date,
            "lines": all_lines,
            "part_daily": part_daily_records,
            "weekly": weekly_summary,
            "week_parts": week_part_rows,
            "crm_daily_act": crm_daily_act_records,
            "calendar_weeks": calendar_weeks_rows,
        },
        "manpower": manpower_payload,
        "missing_price_exceptions": missing_price_exceptions,
    }


def build_scoped_data_for_user(
    full_payload: Dict[str, Any],
    user_dict: Optional[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Filter a full dashboard payload strictly according to user role, assigned MF, and assigned shift.
    When `user_dict` is None (open mode) or executive (`PLANT_HEAD` / `OPERATION_HEAD`), returns full data.
    """
    if not user_dict:
        return full_payload

    role = str(user_dict.get("role") or "").upper()
    if role in ("PLANT_HEAD", "OPERATION_HEAD", "ADMIN", "EXECUTIVE_VIEWER"):
        return full_payload

    assigned_mf = str(user_dict.get("assigned_mf") or "ALL")
    assigned_shift = str(user_dict.get("assigned_shift") or "ALL")
    meta = dict(full_payload.get("meta") or {})
    default_ref = meta.get("default_ref_date", "")

    empty_rmpm = {
        "available": False,
        "cutoff_date": default_ref,
        "dates": [],
        "suppliers": [],
        "weeks": [],
        "part1": [],
        "part2": [],
        "solean": [],
        "hyundai": [],
    }
    empty_crm = {
        "available": False,
        "cutoff_date": default_ref,
        "cutoff_week": 1,
        "weeks": [],
        "lines": [],
        "rows": [],
    }
    empty_daily_exec = {
        "cutoff_date": default_ref,
        "lines": [],
        "part_daily": [],
        "weekly": [],
        "week_parts": [],
        "crm_daily_act": [],
        "calendar_weeks": [],
    }
    empty_manpower = {
        "available": False,
        "units": [],
        "shifts": [],
        "categories": [],
        "dates": [],
        "records": [],
        "employees": [],
        "requirements_by_month": {},
        "working_days_by_month": {},
    }

    products = full_payload.get("products") or []
    planner_rows = full_payload.get("planner_rows") or []
    tl_actuals = full_payload.get("team_leader_actuals") or []
    deviations = full_payload.get("deviations") or []
    audit_log = full_payload.get("workflow_audit_log") or []
    recon = full_payload.get("daily_reconciliation") or []
    daily_events = full_payload.get("daily_events") or []

    # 1. TEAM LEADER: assigned MF & shift entry + shift 4M logs
    if role == "TEAM_LEADER":
        scoped_prods = [
            {
                "part": p["part"],
                "name": p["name"],
                "mf": p["mf"],
                "line": p["line"],
                "daily_act": p.get("daily_act") or {},
            }
            for p in products
            if mf_matches(assigned_mf, p.get("mf"))
        ]
        return {
            "meta": {**meta, "minifactories": [assigned_mf]},
            "products": scoped_prods,
            "daily_events": [],
            "daily_reconciliation": [r for r in recon if mf_matches(assigned_mf, r.get("mf"))],
            "deviations": [d for d in deviations if mf_matches(assigned_mf, d.get("Mini Factory"))],
            "callouts": [],
            "manpower_actions": {},
            "planner_rows": [r for r in planner_rows if mf_matches(assigned_mf, r.get("mf"))],
            "team_leader_actuals": [
                a
                for a in tl_actuals
                if mf_matches(assigned_mf, a.get("mf"))
                and shift_matches(assigned_shift, a.get("shift"))
            ],
            "workflow_audit_log": [
                l
                for l in audit_log
                if mf_matches(assigned_mf, l.get("mf"))
                and (not l.get("shift") or l.get("shift") == "ALL" or shift_matches(assigned_shift, l.get("shift")))
            ],
            "rmpm": empty_rmpm,
            "crm": empty_crm,
            "daily_exec": empty_daily_exec,
            "manpower": empty_manpower,
            "missing_price_exceptions": [],
        }

    # 2. SHIFT SUPERVISOR: all plant MFs, strictly for login-selected shift (verify-only)
    if role == "SHIFT_SUPERVISOR":
        return {
            "meta": meta,
            "products": [
                {
                    "part": p["part"],
                    "name": p["name"],
                    "mf": p["mf"],
                    "line": p["line"],
                    "daily_act": p.get("daily_act") or {},
                }
                for p in products
            ],
            "daily_events": [],
            "daily_reconciliation": recon,
            "deviations": [
                d
                for d in deviations
                if not d.get("Shift") or d.get("Shift") == "ALL" or shift_matches(assigned_shift, d.get("Shift"))
            ],
            "callouts": [],
            "manpower_actions": {},
            "planner_rows": planner_rows,
            "team_leader_actuals": [
                a for a in tl_actuals if shift_matches(assigned_shift, a.get("shift"))
            ],
            "workflow_audit_log": [
                l
                for l in audit_log
                if not l.get("shift") or l.get("shift") == "ALL" or shift_matches(assigned_shift, l.get("shift"))
            ],
            "rmpm": empty_rmpm,
            "crm": empty_crm,
            "daily_exec": empty_daily_exec,
            "manpower": empty_manpower,
            "missing_price_exceptions": [],
        }

    # 3. PRODUCTION PLANNER: Production Planner + CRM Rollover across MFs
    if role == "PRODUCTION_PLANNER":
        return {
            "meta": meta,
            "products": [
                {
                    "part": p["part"],
                    "name": p["name"],
                    "mf": p["mf"],
                    "line": p["line"],
                    "daily_act": p.get("daily_act") or {},
                }
                for p in products
            ],
            "daily_events": [],
            "daily_reconciliation": recon,
            "deviations": [],
            "callouts": [],
            "manpower_actions": {},
            "planner_rows": planner_rows,
            "team_leader_actuals": [],
            "workflow_audit_log": [],
            "rmpm": empty_rmpm,
            "crm": full_payload.get("crm") or empty_crm,
            "daily_exec": empty_daily_exec,
            "manpower": empty_manpower,
            "missing_price_exceptions": [],
        }

    # 4. PRODUCTION COORDINATOR: assigned MF (Plan vs Actual + Planner + Accept/Reject)
    if role == "PRODUCTION_COORDINATOR":
        scoped_products = [p for p in products if mf_matches(assigned_mf, p.get("mf"))]
        scoped_part_set = {p["part"] for p in scoped_products}
        return {
            "meta": {**meta, "minifactories": [assigned_mf]},
            "products": scoped_products,
            "daily_events": [e for e in daily_events if e.get("part") in scoped_part_set],
            "daily_reconciliation": [r for r in recon if mf_matches(assigned_mf, r.get("mf"))],
            "deviations": [d for d in deviations if mf_matches(assigned_mf, d.get("Mini Factory"))],
            "callouts": [],
            "manpower_actions": {},
            "planner_rows": [r for r in planner_rows if mf_matches(assigned_mf, r.get("mf"))],
            "team_leader_actuals": [a for a in tl_actuals if mf_matches(assigned_mf, a.get("mf"))],
            "workflow_audit_log": [l for l in audit_log if mf_matches(assigned_mf, l.get("mf"))],
            "rmpm": empty_rmpm,
            "crm": empty_crm,
            "daily_exec": empty_daily_exec,
            "manpower": empty_manpower,
            "missing_price_exceptions": [],
        }

    # 5. MINI FACTORY MANAGER: assigned MF (4M/Escalation, Plan vs Actual, Daily Update, Manpower)
    if role == "MF_MANAGER":
        scoped_products = [p for p in products if mf_matches(assigned_mf, p.get("mf"))]
        scoped_part_set = {p["part"] for p in scoped_products}
        mp = full_payload.get("manpower") or {}
        if mp and mp.get("available"):
            scoped_mp = {
                **mp,
                "units": [u for u in (mp.get("units") or []) if mf_matches(assigned_mf, u)],
                "records": [r for r in (mp.get("records") or []) if mf_matches(assigned_mf, r.get("unit"))],
                "employees": [e for e in (mp.get("employees") or []) if mf_matches(assigned_mf, e.get("unit"))],
            }
        else:
            scoped_mp = empty_manpower
        daily_exec = full_payload.get("daily_exec") or empty_daily_exec
        return {
            "meta": {**meta, "minifactories": [assigned_mf]},
            "products": scoped_products,
            "daily_events": [e for e in daily_events if e.get("part") in scoped_part_set],
            "daily_reconciliation": [r for r in recon if mf_matches(assigned_mf, r.get("mf"))],
            "deviations": [d for d in deviations if mf_matches(assigned_mf, d.get("Mini Factory"))],
            "callouts": full_payload.get("callouts") or [],
            "manpower_actions": full_payload.get("manpower_actions") or {},
            "planner_rows": [r for r in planner_rows if mf_matches(assigned_mf, r.get("mf"))],
            "team_leader_actuals": [a for a in tl_actuals if mf_matches(assigned_mf, a.get("mf"))],
            "workflow_audit_log": [l for l in audit_log if mf_matches(assigned_mf, l.get("mf"))],
            "rmpm": empty_rmpm,
            "crm": empty_crm,
            "daily_exec": {
                **daily_exec,
                "part_daily": [p for p in (daily_exec.get("part_daily") or []) if mf_matches(assigned_mf, p.get("mf"))],
                "week_parts": [w for w in (daily_exec.get("week_parts") or []) if mf_matches(assigned_mf, w.get("mf"))],
                "crm_daily_act": [
                    c for c in (daily_exec.get("crm_daily_act") or [])
                    if (mf_matches(assigned_mf, c.get("mf")) if c.get("mf") else c.get("part") in scoped_part_set)
                ],
            },
            "manpower": scoped_mp,
            "missing_price_exceptions": [],
        }

    return full_payload
