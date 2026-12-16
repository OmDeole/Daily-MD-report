"""
File slot registry, multi-month period helpers (`YYYY-MM`), Django permission
codenames, strict filename/folder matcher, and pre-upload Excel header rules.
"""
from __future__ import annotations

import datetime as dt
import os
import re
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
from zoneinfo import ZoneInfo

APP_LABEL = "executive_mis"
ALLOWED_EXCEL_EXTENSIONS = (".xlsx", ".xls", ".xlsm", ".csv")

# Plant Workflow & Executive Roles (matching upstream 48d83ce)
PLANT_ROLES: Tuple[str, ...] = (
    "TEAM_LEADER",
    "SHIFT_SUPERVISOR",
    "PRODUCTION_PLANNER",
    "PRODUCTION_COORDINATOR",
    "MF_MANAGER",
    "PLANT_HEAD",
    "OPERATION_HEAD",
)

ROLE_LABELS: Dict[str, str] = {
    "TEAM_LEADER": "Team Leader",
    "SHIFT_SUPERVISOR": "Shift Supervisor",
    "PRODUCTION_PLANNER": "Production Planner",
    "PRODUCTION_COORDINATOR": "Production Coordinator",
    "MF_MANAGER": "Mini Factory Manager",
    "PLANT_HEAD": "Plant Head",
    "OPERATION_HEAD": "Operation Head",
}

ALLOWED_SCOPE_MFS = ("ALL", "MF1", "MF2", "MF3", "Machining")
ALLOWED_SCOPE_SHIFTS = ("ALL", "A", "B", "C")


def role_requires_login_shift(role: str) -> bool:
    return str(role or "").strip().upper() in ("TEAM_LEADER", "SHIFT_SUPERVISOR")


def normalize_mf_scope(raw: Any) -> str:
    s = str(raw or "ALL").strip()
    up = s.upper()
    if not up or up == "ALL":
        return "ALL"
    if up in ("MF1", "M1", "MINI FACTORY 1", "MINIFACTORY 1"):
        return "MF1"
    if up in ("MF2", "M2", "MINI FACTORY 2", "MINIFACTORY 2"):
        return "MF2"
    if up in ("MF3", "M3", "MINI FACTORY 3", "MINIFACTORY 3"):
        return "MF3"
    if "MACHINING" in up or up in ("M/C", "MC"):
        return "Machining"
    return "ALL"


def normalize_shift_scope(raw: Any) -> str:
    up = re.sub(r"^SHIFT\s+", "", str(raw or "ALL").strip().upper())
    if up in ("A", "B", "C"):
        return up
    return "ALL"


def mf_matches(scope_mf: str, target_mf: str) -> bool:
    n_scope = normalize_mf_scope(scope_mf)
    if n_scope == "ALL":
        return True
    return n_scope == normalize_mf_scope(target_mf)


def shift_matches(scope_shift: str, target_shift: str) -> bool:
    n_scope = normalize_shift_scope(scope_shift)
    if n_scope == "ALL":
        return True
    return n_scope == normalize_shift_scope(target_shift)


def get_plant_today_iso() -> str:
    try:
        return dt.datetime.now(ZoneInfo("Asia/Kolkata")).date().isoformat()
    except Exception:
        return dt.datetime.now(dt.timezone.utc).date().isoformat()

PERIOD_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")
MONTH_NAMES = ("Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec")


def get_default_period_ym() -> str:
    from django.conf import settings

    configured = str(getattr(settings, "MIS_DEFAULT_PERIOD_YM", "") or "").strip()
    if PERIOD_RE.match(configured):
        return configured
    now = dt.datetime.now(dt.timezone.utc)
    return f"{now.year:04d}-{now.month:02d}"


def is_valid_period_ym(val: Any) -> bool:
    return isinstance(val, str) and bool(PERIOD_RE.match(val.strip()))


def normalize_period_ym(raw: Any = None) -> str:
    s = str(raw or "").strip()
    if PERIOD_RE.match(s):
        return s
    return get_default_period_ym()


def format_period_label(period_ym: str) -> str:
    safe = normalize_period_ym(period_ym)
    y_str, m_str = safe.split("-")
    m_idx = int(m_str) - 1
    mon = MONTH_NAMES[m_idx] if 0 <= m_idx < 12 else m_str
    return f"{mon} {y_str}"


@dataclass(frozen=True)
class FileSlotSpec:
    slot: str
    label: str
    description: str
    canonical_subfolder: str  # "" for period root, "Manpower Data", "Manpower Data/MF1", etc.
    canonical_filename: str   # Used for singleton slots; empty for multi-file unit attendance slots
    filename_stems: Tuple[str, ...]
    perm_codename: str
    perm_label: str
    is_singleton: bool = True
    is_core_required: bool = False        # Required by build_strict_data() core 4 check
    ui_required: bool = False             # Shown as "Required" vs "Optional" in modal status cards
    show_in_standard_grid: bool = False   # Shown in the 11-card modal grid
    required_keywords: Tuple[str, ...] = ()


FILE_SLOTS: Tuple[FileSlotSpec, ...] = (
    FileSlotSpec(
        slot="calendar",
        label="Plant Working Calendar (Calendar.xlsx)",
        description="Working days & week numbers",
        canonical_subfolder="",
        canonical_filename="Calendar.xlsx",
        filename_stems=("calendar",),
        perm_codename="upload_calendar",
        perm_label="Can upload Calendar.xlsx",
        is_singleton=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("date",),
    ),
    FileSlotSpec(
        slot="crm",
        label="CRM Weekly Plan (CRM.xlsx)",
        description="Weekly CRM plan by line",
        canonical_subfolder="",
        canonical_filename="CRM.xlsx",
        filename_stems=("crm",),
        perm_codename="upload_crm",
        perm_label="Can upload CRM.xlsx",
        is_singleton=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("part no", "description"),
    ),
    FileSlotSpec(
        slot="demand",
        label="Monthly Demand (Demand.xlsx)",
        description="Monthly demand & target",
        canonical_subfolder="",
        canonical_filename="Demand.xlsx",
        filename_stems=("demand",),
        perm_codename="upload_demand",
        perm_label="Can upload Demand.xlsx",
        is_singleton=True,
        is_core_required=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="exchange",
        label="Exchange Rate (Exchange Rate.xlsx)",
        description="Currency rates",
        canonical_subfolder="",
        canonical_filename="Exchange Rate.xlsx",
        filename_stems=("exchange rate", "exchange_rate", "exchangerate"),
        perm_codename="upload_exchange",
        perm_label="Can upload Exchange Rate.xlsx",
        is_singleton=True,
        ui_required=False,
        show_in_standard_grid=True,
    ),
    FileSlotSpec(
        slot="master",
        label="Part Master (Master.xlsx)",
        description="Part master, line & MF map",
        canonical_subfolder="",
        canonical_filename="Master.xlsx",
        filename_stems=("master",),
        perm_codename="upload_master",
        perm_label="Can upload Master.xlsx",
        is_singleton=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="mb51",
        label="SAP MB51 Production & Goods Movements (Mb51.xlsx)",
        description="SAP MB51 actual production",
        canonical_subfolder="",
        canonical_filename="Mb51.xlsx",
        filename_stems=("mb51",),
        perm_codename="upload_mb51",
        perm_label="Can upload Mb51.xlsx",
        is_singleton=True,
        is_core_required=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("material", "movement", "quantity", "date"),
    ),
    FileSlotSpec(
        slot="mb52",
        label="SAP MB52 Plant Stock (MB52.xlsx)",
        description="SAP MB52 plant stock",
        canonical_subfolder="",
        canonical_filename="MB52.xlsx",
        filename_stems=("mb52",),
        perm_codename="upload_mb52",
        perm_label="Can upload MB52.xlsx",
        is_singleton=True,
        ui_required=False,
        show_in_standard_grid=True,
        required_keywords=("material",),
    ),
    FileSlotSpec(
        slot="price",
        label="Sales Unit Price Master (Price.xlsx)",
        description="Unit sales price list",
        canonical_subfolder="",
        canonical_filename="Price.xlsx",
        filename_stems=("price",),
        perm_codename="upload_price",
        perm_label="Can upload Price.xlsx",
        is_singleton=True,
        is_core_required=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("part", "price"),
    ),
    FileSlotSpec(
        slot="prod_plan",
        label="Production Plan (Production Plan.xlsx)",
        description="Daily MF production plan",
        canonical_subfolder="",
        canonical_filename="Production Plan.xlsx",
        filename_stems=("production plan", "production_plan", "productionplan"),
        perm_codename="upload_prod_plan",
        perm_label="Can upload Production Plan.xlsx",
        is_singleton=True,
        is_core_required=True,
        ui_required=True,
        show_in_standard_grid=True,
        required_keywords=("part", "product", "date", "mini factory", "total"),
    ),
    FileSlotSpec(
        slot="rmpm",
        label="Critical RMPM Monitoring (Critical_RMPM_Input.xlsx)",
        description="Critical RMPM & customer stock",
        canonical_subfolder="",
        canonical_filename="Critical_RMPM_Input.xlsx",
        filename_stems=("critical_rmpm_input", "critical rmpm input", "critical_rmpm"),
        perm_codename="upload_rmpm",
        perm_label="Can upload Critical_RMPM_Input.xlsx",
        is_singleton=True,
        ui_required=False,
        show_in_standard_grid=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="manpower_req",
        label="Manpower Requirement Plan (Manpower Requirement.xlsx)",
        description="Daily manpower requirement",
        canonical_subfolder="Manpower Data",
        canonical_filename="Manpower Requirement.xlsx",
        filename_stems=("manpower requirement", "manpower_requirement", "manpowerrequirement"),
        perm_codename="upload_manpower_req",
        perm_label="Can upload Manpower Requirement.xlsx",
        is_singleton=True,
        ui_required=False,
        show_in_standard_grid=True,
    ),
    FileSlotSpec(
        slot="deviation_log",
        label="4M Deviation Log Import (Executive_4M_Deviation_Log.xlsx)",
        description="4M deviation log workbook",
        canonical_subfolder="",
        canonical_filename="Executive_4M_Deviation_Log.xlsx",
        filename_stems=("executive_4m_deviation_log", "executive 4m deviation log"),
        perm_codename="upload_deviation_log",
        perm_label="Can upload Executive_4M_Deviation_Log.xlsx",
        is_singleton=True,
        ui_required=False,
        show_in_standard_grid=False,
    ),
    FileSlotSpec(
        slot="manpower_mf1",
        label="MF1 Attendance Workbook(s)",
        description="MF1 attendance sheets",
        canonical_subfolder="Manpower Data/MF1",
        canonical_filename="",
        filename_stems=(),
        perm_codename="upload_manpower_mf1",
        perm_label="Can upload MF1 Manpower Attendance Excel files",
        is_singleton=False,
    ),
    FileSlotSpec(
        slot="manpower_mf2",
        label="MF2 Attendance Workbook(s)",
        description="MF2 attendance sheets",
        canonical_subfolder="Manpower Data/MF2",
        canonical_filename="",
        filename_stems=(),
        perm_codename="upload_manpower_mf2",
        perm_label="Can upload MF2 Manpower Attendance Excel files",
        is_singleton=False,
    ),
    FileSlotSpec(
        slot="manpower_mf3",
        label="MF3 Attendance Workbook(s)",
        description="MF3 attendance sheets",
        canonical_subfolder="Manpower Data/MF3",
        canonical_filename="",
        filename_stems=(),
        perm_codename="upload_manpower_mf3",
        perm_label="Can upload MF3 Manpower Attendance Excel files",
        is_singleton=False,
    ),
    FileSlotSpec(
        slot="manpower_machining",
        label="Machining Attendance Workbook(s)",
        description="Machining attendance sheets",
        canonical_subfolder="Manpower Data/Machining",
        canonical_filename="",
        filename_stems=(),
        perm_codename="upload_manpower_machining",
        perm_label="Can upload Machining Manpower Attendance Excel files",
        is_singleton=False,
    ),
)

SLOT_MAP: Dict[str, FileSlotSpec] = {s.slot: s for s in FILE_SLOTS}
STANDARD_GRID_SPECS: Tuple[FileSlotSpec, ...] = tuple(
    s for s in FILE_SLOTS if s.show_in_standard_grid
)

MANPOWER_UNIT_TO_SLOT: Dict[str, str] = {
    "MF1": "manpower_mf1",
    "MF2": "manpower_mf2",
    "MF3": "manpower_mf3",
    "Machining": "manpower_machining",
}

GENERATED_SLOT_4M_LOG = "generated_4m_log"
GENERATED_4M_REL_PATH = "Executive_4M_Deviation_Log.xlsx"
GENERATED_CRM_REL_PATH = "CRM_Weekly_Rollover_Plan.xlsx"

ACTION_PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ("view_mis_dashboard", "Can view Executive MIS Dashboard and download input files"),
    ("upload_all_mis_files", "Can upload ALL MIS Excel input files (master uploader)"),
    ("manage_mis_periods", "Can create or open monthly reporting period databases"),
    ("manage_4m_deviations", "Can add, edit, and delete 4M Deviations & Escalations"),
    ("manage_callouts", "Can add and delete Dashboard Callout Notes"),
    ("manage_manpower_actions", "Can update HR status & Supervisor action on Manpower Watchlist"),
    ("run_crm_rollover", "Can trigger CRM Weekly Rollover Engine rebuild"),
)

ALL_INPUT_MODEL_PERMISSIONS: Tuple[Tuple[str, str], ...] = tuple(
    [(s.perm_codename, s.perm_label) for s in FILE_SLOTS] + list(ACTION_PERMISSIONS)
)

SINGLETON_STEM_TO_SLOT: Dict[str, FileSlotSpec] = {
    stem: spec for spec in FILE_SLOTS for stem in spec.filename_stems
}

DEVIATION_COLS: List[str] = [
    "Entry_ID",
    "Key",
    "Level",
    "Mini Factory",
    "Product Number",
    "Product Name",
    "4M Category",
    "Issues",
    "Action Taken",
    "Responsible",
    "Target Date",
    "Recoverable",
    "Escalation",
    "Status",
    "Updated At",
]


def sanitize_excel_filename(raw_name: str) -> str:
    base = os.path.basename((raw_name or "").replace("\\", "/")).strip()
    safe = re.sub(r"[^a-zA-Z0-9._\-\s]", "", base).strip()
    return safe or "uploaded_file.xlsx"


def detect_manpower_unit_from_path_or_name(
    rel_path: str, base_name: str, explicit_subfolder: str = ""
) -> Optional[str]:
    """
    Matches `detectManpowerUnitFromPathOrName` in updated code (`MF1` / `MF2` / `MF3` / `Machining`),
    checking explicit subfolder first, then folder segments in `rel_path`, then filename stem.
    """
    combined_path = (
        f"{explicit_subfolder}/{rel_path}" if explicit_subfolder else (rel_path or base_name)
    )
    segs = [
        s.strip().lower()
        for s in combined_path.replace("\\", "/").split("/")
        if s.strip()
    ]
    dir_segs = segs[:-1] if len(segs) > 1 else (
        [s.strip().lower() for s in explicit_subfolder.replace("\\", "/").split("/") if s.strip()]
        if explicit_subfolder
        else []
    )
    for seg in reversed(dir_segs):
        if seg in ("mf1", "mf-1", "mf 1", "m1", "mini factory 1"):
            return "MF1"
        if seg in ("mf2", "mf-2", "mf 2", "m2", "mini factory 2"):
            return "MF2"
        if seg in ("mf3", "mf-3", "mf 3", "m3", "mini factory 3"):
            return "MF3"
        if seg in ("machining", "m/c", "mc") or "machining" in seg:
            return "Machining"

    stem = os.path.splitext(base_name)[0].strip().lower()
    if re.match(r"^mf[\s_-]?1\b", stem) or ("mf1" in stem and "att" in stem):
        return "MF1"
    if re.match(r"^mf[\s_-]?2\b", stem) or ("mf2" in stem and "att" in stem):
        return "MF2"
    if re.match(r"^mf[\s_-]?3\b", stem) or ("mf3" in stem and "att" in stem):
        return "MF3"
    if re.match(r"^machining\b", stem) or ("machining" in stem and "att" in stem):
        return "Machining"
    return None


@dataclass(frozen=True)
class MatchedUploadTarget:
    matched: bool
    slot_spec: Optional[FileSlotSpec]
    safe_name: str
    rel_dest: str
    category: str
    reason: str = ""


def match_required_input_file(
    original_name: str, rel_path: str = "", explicit_subfolder: str = ""
) -> MatchedUploadTarget:
    """
    Strict filename & relative-path router supporting BOTH:
    - Full folder drag/picker uploads (`webkitdirectory` sending `relPaths`)
    - Individual / multi-file uploads (and legacy `subfolder` form param)
    Unmatched files in a folder return `matched=False` so they can be skipped cleanly.
    """
    base_raw = os.path.basename((original_name or rel_path or "").replace("\\", "/")).strip()
    if not base_raw or base_raw.startswith("~$") or base_raw.startswith("."):
        return MatchedUploadTarget(False, None, "", "", "", "Temporary or hidden file")

    stem_raw, ext_raw = os.path.splitext(base_raw)
    ext = ext_raw.lower()
    if ext not in ALLOWED_EXCEL_EXTENSIONS:
        return MatchedUploadTarget(False, None, base_raw, "", "", "Unsupported file type")

    norm_stem = re.sub(r"\s+", " ", stem_raw.strip().lower())
    if "crm_weekly_rollover" in norm_stem or "crm weekly rollover" in norm_stem:
        return MatchedUploadTarget(
            False,
            None,
            base_raw,
            "",
            "",
            "Generated rollover output is stored directly in the database",
        )

    # 1. Check standard singleton input specs
    if norm_stem in SINGLETON_STEM_TO_SLOT:
        spec = SINGLETON_STEM_TO_SLOT[norm_stem]
        # Prevent sneaking a root singleton file into a Manpower unit subfolder
        if explicit_subfolder:
            mp_sub = detect_manpower_unit_from_path_or_name("", "", explicit_subfolder)
            if mp_sub:
                return MatchedUploadTarget(
                    False,
                    None,
                    base_raw,
                    "",
                    "",
                    f"'{base_raw}' belongs to '{spec.canonical_subfolder or 'Root'}', not '{explicit_subfolder}'",
                )
        target_name = spec.canonical_filename
        rel_dest = (
            f"{spec.canonical_subfolder}/{target_name}"
            if spec.canonical_subfolder
            else target_name
        )
        return MatchedUploadTarget(
            matched=True,
            slot_spec=spec,
            safe_name=target_name,
            rel_dest=rel_dest,
            category=spec.canonical_subfolder or "Standard Input",
        )

    # 2. Check Manpower unit attendance files (MF1 / MF2 / MF3 / Machining)
    mp_unit = detect_manpower_unit_from_path_or_name(rel_path or base_raw, base_raw, explicit_subfolder)
    if mp_unit and "requirement" not in norm_stem:
        safe_file = sanitize_excel_filename(base_raw)
        spec = SLOT_MAP[MANPOWER_UNIT_TO_SLOT[mp_unit]]
        return MatchedUploadTarget(
            matched=True,
            slot_spec=spec,
            safe_name=safe_file,
            rel_dest=f"Manpower Data/{mp_unit}/{safe_file}",
            category=f"Manpower Data/{mp_unit}",
        )

    return MatchedUploadTarget(
        False, None, base_raw, "", "", "Filename does not match required input list"
    )
