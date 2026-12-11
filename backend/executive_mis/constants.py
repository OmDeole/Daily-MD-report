"""
File slot registry, Django permission codenames, allowed subfolders, and
expected Excel column rules for pre-upload validation.
"""
from __future__ import annotations

import os
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Sequence, Tuple

APP_LABEL = "executive_mis"
ALLOWED_EXCEL_EXTENSIONS = (".xlsx", ".xls", ".xlsm", ".csv")


@dataclass(frozen=True)
class FileSlotSpec:
    slot: str
    label: str
    canonical_subfolder: str  # "" for Root, "Manpower Data", "Manpower Data/MF1", etc.
    canonical_filename: str   # Used for singleton slots; empty for multi-file folder slots
    filename_stems: Tuple[str, ...]  # Lowercase filename stems matched for singleton slots
    perm_codename: str        # Django auth.Permission codename on InputFileUpload
    perm_label: str
    is_singleton: bool = True  # True = new upload replaces active slot; False = replaces same rel_path
    is_required_for_dashboard: bool = False
    required_keywords: Tuple[str, ...] = ()  # Header keywords checked before accepting upload


FILE_SLOTS: Tuple[FileSlotSpec, ...] = (
    FileSlotSpec(
        slot="crm",
        label="CRM Weekly Plan (CRM.xlsx)",
        canonical_subfolder="",
        canonical_filename="CRM.xlsx",
        filename_stems=("crm",),
        perm_codename="upload_crm",
        perm_label="Can upload CRM.xlsx",
        is_singleton=True,
        required_keywords=("part no", "description"),
    ),
    FileSlotSpec(
        slot="prod_plan",
        label="Production Plan (Production Plan.xlsx)",
        canonical_subfolder="",
        canonical_filename="Production Plan.xlsx",
        filename_stems=("production plan", "production_plan"),
        perm_codename="upload_prod_plan",
        perm_label="Can upload Production Plan.xlsx",
        is_singleton=True,
        is_required_for_dashboard=True,
        required_keywords=("part", "product", "date", "mini factory", "total"),
    ),
    FileSlotSpec(
        slot="demand",
        label="Monthly Demand (Demand.xlsx)",
        canonical_subfolder="",
        canonical_filename="Demand.xlsx",
        filename_stems=("demand",),
        perm_codename="upload_demand",
        perm_label="Can upload Demand.xlsx",
        is_singleton=True,
        is_required_for_dashboard=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="calendar",
        label="Plant Working Calendar (Calendar.xlsx)",
        canonical_subfolder="",
        canonical_filename="Calendar.xlsx",
        filename_stems=("calendar",),
        perm_codename="upload_calendar",
        perm_label="Can upload Calendar.xlsx",
        is_singleton=True,
        required_keywords=("date",),
    ),
    FileSlotSpec(
        slot="exchange",
        label="Exchange Rate (Exchange Rate.xlsx)",
        canonical_subfolder="",
        canonical_filename="Exchange Rate.xlsx",
        filename_stems=("exchange rate", "exchange_rate"),
        perm_codename="upload_exchange",
        perm_label="Can upload Exchange Rate.xlsx",
        is_singleton=True,
    ),
    FileSlotSpec(
        slot="master",
        label="Part Master (Master.xlsx)",
        canonical_subfolder="",
        canonical_filename="Master.xlsx",
        filename_stems=("master",),
        perm_codename="upload_master",
        perm_label="Can upload Master.xlsx",
        is_singleton=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="mb51",
        label="SAP MB51 Production & Goods Movements (Mb51.xlsx)",
        canonical_subfolder="",
        canonical_filename="Mb51.xlsx",
        filename_stems=("mb51",),
        perm_codename="upload_mb51",
        perm_label="Can upload Mb51.xlsx",
        is_singleton=True,
        is_required_for_dashboard=True,
        required_keywords=("material", "movement", "quantity", "date"),
    ),
    FileSlotSpec(
        slot="mb52",
        label="SAP MB52 Plant Stock (MB52.xlsx)",
        canonical_subfolder="",
        canonical_filename="MB52.xlsx",
        filename_stems=("mb52",),
        perm_codename="upload_mb52",
        perm_label="Can upload MB52.xlsx",
        is_singleton=True,
        required_keywords=("material",),
    ),
    FileSlotSpec(
        slot="price",
        label="Sales Unit Price Master (Price.xlsx)",
        canonical_subfolder="",
        canonical_filename="Price.xlsx",
        filename_stems=("price",),
        perm_codename="upload_price",
        perm_label="Can upload Price.xlsx",
        is_singleton=True,
        is_required_for_dashboard=True,
        required_keywords=("part", "price"),
    ),
    FileSlotSpec(
        slot="rmpm",
        label="Critical RMPM Monitoring (Critical_RMPM_Input.xlsx)",
        canonical_subfolder="",
        canonical_filename="Critical_RMPM_Input.xlsx",
        filename_stems=("critical_rmpm_input", "critical rmpm input"),
        perm_codename="upload_rmpm",
        perm_label="Can upload Critical_RMPM_Input.xlsx",
        is_singleton=True,
        required_keywords=("part",),
    ),
    FileSlotSpec(
        slot="deviation_log",
        label="4M Deviation Log Import (Executive_4M_Deviation_Log.xlsx)",
        canonical_subfolder="",
        canonical_filename="Executive_4M_Deviation_Log.xlsx",
        filename_stems=("executive_4m_deviation_log", "executive 4m deviation log"),
        perm_codename="upload_deviation_log",
        perm_label="Can upload Executive_4M_Deviation_Log.xlsx",
        is_singleton=True,
    ),
    FileSlotSpec(
        slot="manpower_req",
        label="Manpower Requirement Plan (Manpower Requirement.xlsx)",
        canonical_subfolder="Manpower Data",
        canonical_filename="Manpower Requirement.xlsx",
        filename_stems=("manpower requirement", "manpower_requirement"),
        perm_codename="upload_manpower_req",
        perm_label="Can upload Manpower Requirement.xlsx",
        is_singleton=True,
    ),
    FileSlotSpec(
        slot="manpower_mf1",
        label="MF1 Attendance Workbook(s)",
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
        canonical_subfolder="Manpower Data/Machining",
        canonical_filename="",
        filename_stems=(),
        perm_codename="upload_manpower_machining",
        perm_label="Can upload Machining Manpower Attendance Excel files",
        is_singleton=False,
    ),
)

SLOT_MAP: Dict[str, FileSlotSpec] = {s.slot: s for s in FILE_SLOTS}

# Generated output slots stored in MinIO and listed in the Input Folder modal
GENERATED_SLOT_CRM_ROLLOVER = "generated_crm_rollover"
GENERATED_SLOT_4M_LOG = "generated_4m_log"

GENERATED_CRM_REL_PATH = "CRM_Weekly_Rollover_Plan.xlsx"
GENERATED_4M_REL_PATH = "Executive_4M_Deviation_Log.xlsx"

# Action-level Django permissions (in addition to per-file-slot upload_* permissions)
ACTION_PERMISSIONS: Tuple[Tuple[str, str], ...] = (
    ("view_mis_dashboard", "Can view Executive MIS Dashboard and download input files"),
    ("upload_all_mis_files", "Can upload ALL MIS Excel input files (master uploader)"),
    ("manage_4m_deviations", "Can add, edit, and delete 4M Deviations & Escalations"),
    ("manage_callouts", "Can add and delete Dashboard Callout Notes"),
    ("manage_manpower_actions", "Can update HR status & Supervisor action on Manpower Watchlist"),
    ("run_crm_rollover", "Can trigger CRM Weekly Rollover Engine rebuild"),
)

ALL_INPUT_MODEL_PERMISSIONS: Tuple[Tuple[str, str], ...] = tuple(
    [(s.perm_codename, s.perm_label) for s in FILE_SLOTS] + list(ACTION_PERMISSIONS)
)

# Subfolder normalization map (accepts both frontend dropdown values and short folder names)
SUBFOLDER_ALIASES: Dict[str, str] = {
    "": "",
    "/": "",
    "input": "",
    "/input": "",
    "manpower data": "Manpower Data",
    "manpower data/mf1": "Manpower Data/MF1",
    "mf1": "Manpower Data/MF1",
    "manpower data/mf2": "Manpower Data/MF2",
    "mf2": "Manpower Data/MF2",
    "manpower data/mf3": "Manpower Data/MF3",
    "mf3": "Manpower Data/MF3",
    "manpower data/machining": "Manpower Data/Machining",
    "machining": "Manpower Data/Machining",
}

ATTENDANCE_SUBFOLDER_TO_SLOT: Dict[str, str] = {
    "Manpower Data/MF1": "manpower_mf1",
    "Manpower Data/MF2": "manpower_mf2",
    "Manpower Data/MF3": "manpower_mf3",
    "Manpower Data/Machining": "manpower_machining",
}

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
    base = os.path.basename(raw_name or "").strip()
    safe = re.sub(r"[^a-zA-Z0-9._\-\s]", "", base).strip()
    return safe or "uploaded_file.xlsx"


def normalize_subfolder(raw_subfolder: Optional[str]) -> str:
    cleaned = (raw_subfolder or "").strip().replace("\\", "/").strip("/")
    key = cleaned.lower()
    if key in SUBFOLDER_ALIASES:
        return SUBFOLDER_ALIASES[key]
    raise ValueError(
        f"Invalid upload target subfolder '{raw_subfolder}'. "
        "Allowed targets: Root, Manpower Data, Manpower Data/MF1, MF2, MF3, Machining."
    )


def resolve_upload_slot_and_rel_path(
    raw_filename: str, raw_subfolder: Optional[str] = ""
) -> Tuple[FileSlotSpec, str, str]:
    """
    Deterministically maps (uploaded filename, selected subfolder) -> (FileSlotSpec, safe_name, rel_path).
    Prevents path traversal and prevents sneaking root files into attendance subfolders (or vice versa).
    """
    safe_name = sanitize_excel_filename(raw_filename)
    if safe_name.startswith("~$"):
        raise ValueError("Temporary Excel lock files (~$...) cannot be uploaded.")

    stem_raw, ext_raw = os.path.splitext(safe_name)
    ext = ext_raw.lower()
    if ext not in ALLOWED_EXCEL_EXTENSIONS:
        raise ValueError(
            f"Unsupported file extension '{ext_raw}' on '{safe_name}'. "
            f"Allowed: {', '.join(ALLOWED_EXCEL_EXTENSIONS)}"
        )

    norm_stem = re.sub(r"\s+", " ", stem_raw.strip().lower())
    norm_sub = normalize_subfolder(raw_subfolder)

    # Case 1: Uploaded into one of the 4 Manpower unit folders (MF1 / MF2 / MF3 / Machining)
    if norm_sub in ATTENDANCE_SUBFOLDER_TO_SLOT:
        if norm_stem in SINGLETON_STEM_TO_SLOT:
            matched = SINGLETON_STEM_TO_SLOT[norm_stem]
            raise ValueError(
                f"'{safe_name}' belongs to '{matched.canonical_subfolder or 'Root /Input'}', "
                f"not '{norm_sub}'."
            )
        if "requirement" in norm_stem:
            raise ValueError(
                f"'{safe_name}' looks like Manpower Requirement.xlsx — upload it to 'Manpower Data' instead of '{norm_sub}'."
            )
        slot_spec = SLOT_MAP[ATTENDANCE_SUBFOLDER_TO_SLOT[norm_sub]]
        rel_path = f"{norm_sub}/{safe_name}"
        return slot_spec, safe_name, rel_path

    # Case 2: Uploaded into "Manpower Data"
    if norm_sub == "Manpower Data":
        if norm_stem in ("manpower requirement", "manpower_requirement"):
            spec = SLOT_MAP["manpower_req"]
            rel_path = f"Manpower Data/{safe_name}"
            return spec, safe_name, rel_path
        raise ValueError(
            f"Only 'Manpower Requirement.xlsx' goes directly in 'Manpower Data'. "
            f"For unit attendance sheet '{safe_name}', select Manpower Data/MF1, MF2, MF3, or Machining."
        )

    # Case 3: Uploaded into Root ("")
    if norm_stem in SINGLETON_STEM_TO_SLOT:
        spec = SINGLETON_STEM_TO_SLOT[norm_stem]
        if spec.slot == "manpower_req":
            rel_path = f"Manpower Data/{safe_name}"
        else:
            rel_path = safe_name
        return spec, safe_name, rel_path

    valid_root_names: Sequence[str] = [
        s.canonical_filename for s in FILE_SLOTS if s.canonical_filename
    ]
    raise ValueError(
        f"Unrecognized root input workbook '{safe_name}'. "
        f"Expected one of: {', '.join(valid_root_names)} (or select a Manpower Data/<Unit> target for attendance sheets)."
    )
