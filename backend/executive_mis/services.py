"""
Multi-month (`period_ym = "YYYY-MM"`) transactional upload, MinIO persistence,
PostgreSQL advisory locking, CRM rollover DB persistence, synchronous dashboard
snapshot recomputation, 4M/Callout/HR CRUD, and version rollback services.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import os
import re
import uuid
from typing import Any, Dict, List, Optional, Sequence, Tuple

from django.conf import settings
from django.db import connection, transaction

from .constants import (
    DEVIATION_COLS,
    GENERATED_4M_REL_PATH,
    GENERATED_SLOT_4M_LOG,
    MANPOWER_UNIT_TO_SLOT,
    SLOT_MAP,
    STANDARD_GRID_SPECS,
    FileSlotSpec,
    format_period_label,
    get_plant_today_iso,
    match_required_input_file,
    mf_matches,
    normalize_mf_scope,
    normalize_period_ym,
    normalize_shift_scope,
    shift_matches,
)
from .engine import (
    WorkbookBundle,
    aoa_to_objects,
    build_strict_data,
    compute_crm_rollover_data,
    is_valid_mf,
    merge_production_plan_rows,
    read_all_production_plan_sheets,
)
from .excel_io import (
    parse_workbook_bytes,
    validate_parsed_workbook_for_slot,
    write_sheets_of_dicts_to_xlsx_bytes,
)
from .models import (
    CrmRolloverOutput,
    DailyPlanEntry,
    DashboardCallout,
    DashboardSnapshot,
    Deviation4M,
    InputFileUpload,
    ManpowerAction,
    ParsedWorkbookData,
    ReportingPeriod,
    ShiftActualEntry,
    WorkflowAuditLog,
)
from .storage import build_object_key, get_mis_storage, guess_excel_content_type

PG_MIS_RECOMPUTE_LOCK_ID = 847291045


def acquire_pg_recompute_lock() -> None:
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [PG_MIS_RECOMPUTE_LOCK_ID])


def _auth_user_or_none(user) -> Any:
    if user and getattr(user, "is_authenticated", False):
        return user
    return None


def _period_storage_label(period_ym: str) -> str:
    return format_period_label(period_ym)


# ============================================================================
# MULTI-MONTH REPORTING PERIOD REGISTRY & SUMMARY
# ============================================================================
def register_period(period_ym: str, user=None) -> ReportingPeriod:
    safe_ym = normalize_period_ym(period_ym)
    y_str, m_str = safe_ym.split("-")
    period_obj, _ = ReportingPeriod.objects.get_or_create(
        period_ym=safe_ym,
        defaults={
            "year": int(y_str),
            "month": int(m_str),
            "label": format_period_label(safe_ym),
            "created_by": _auth_user_or_none(user),
        },
    )
    return update_period_stats(safe_ym)


def update_period_stats(period_ym: str) -> ReportingPeriod:
    safe_ym = normalize_period_ym(period_ym)
    y_str, m_str = safe_ym.split("-")
    file_cnt = InputFileUpload.objects.filter(
        period_ym=safe_ym, is_active=True, is_generated=False
    ).count()
    crm_row = CrmRolloverOutput.objects.filter(period_ym=safe_ym).first()
    snap_row = DashboardSnapshot.objects.filter(period_ym=safe_ym).first()

    has_crm = bool(crm_row and crm_row.row_count > 0)
    has_data = bool((snap_row and snap_row.products_count > 0) or file_cnt >= 4)

    period_obj, _ = ReportingPeriod.objects.update_or_create(
        period_ym=safe_ym,
        defaults={
            "year": int(y_str),
            "month": int(m_str),
            "label": format_period_label(safe_ym),
            "file_count": file_cnt,
            "has_crm_rollover": has_crm,
            "has_data": has_data,
        },
    )
    return period_obj


def list_all_periods() -> List[Dict[str, Any]]:
    return [p.to_frontend_dict() for p in ReportingPeriod.objects.all().order_by("-year", "-month")]


def get_period_db_summary(period_ym: str) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    dev_cnt = Deviation4M.objects.filter(period_ym=safe_ym).count()
    co_cnt = DashboardCallout.objects.filter(period_ym=safe_ym).count()
    mp_cnt = ManpowerAction.objects.filter(period_ym=safe_ym).count()
    crm_row = CrmRolloverOutput.objects.filter(period_ym=safe_ym).first()
    snap_row = DashboardSnapshot.objects.filter(period_ym=safe_ym).first()

    return {
        "period_ym": safe_ym,
        "label": format_period_label(safe_ym),
        "deviations_count": dev_cnt,
        "callouts_count": co_cnt,
        "manpower_actions_count": mp_cnt,
        "crm_rollover": (
            {
                "stored": True,
                "row_count": crm_row.row_count,
                "ref_date": crm_row.ref_date,
                "active_week": crm_row.active_week,
                "updated_at": crm_row.updated_at.isoformat() if crm_row.updated_at else "",
            }
            if crm_row
            else {"stored": False, "row_count": 0, "ref_date": "", "active_week": 0, "updated_at": ""}
        ),
        "snapshot": (
            {
                "stored": True,
                "products_count": snap_row.products_count,
                "default_ref_date": snap_row.default_ref_date,
                "updated_at": snap_row.computed_at.isoformat() if snap_row.computed_at else "",
            }
            if snap_row
            else {"stored": False, "products_count": 0, "default_ref_date": "", "updated_at": ""}
        ),
    }


def build_input_files_status(period_ym: str) -> Dict[str, Any]:
    """
    Build the exact status payload consumed by the updated Input Folder & Monthly
    Database Manager modal (`standard_inputs`, `manpower_units`, `db_summary`, `periods`, `files`).
    """
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym)

    active_uploads = list(
        InputFileUpload.objects.select_related("uploaded_by")
        .filter(period_ym=safe_ym, is_active=True)
        .order_by("rel_path")
    )

    by_slot: Dict[str, List[InputFileUpload]] = {}
    files_list: List[Dict[str, Any]] = []
    for f in active_uploads:
        by_slot.setdefault(f.file_slot, []).append(f)
        iso = f.uploaded_at.isoformat()
        files_list.append(
            {
                "name": os.path.basename(f.rel_path) or f.original_filename,
                "relPath": f.rel_path,
                "slot": f.file_slot,
                "size": f.file_size,
                "updatedAt": iso,
                "modified": iso,
                "category": f.subfolder or "Root Input Folder",
                "uploadedBy": f.uploaded_by.get_username() if f.uploaded_by else "system",
            }
        )

    standard_inputs: List[Dict[str, Any]] = []
    for spec in STANDARD_GRID_SPECS:
        matched = (by_slot.get(spec.slot) or [None])[0]
        standard_inputs.append(
            {
                "id": spec.slot,
                "name": spec.canonical_filename,
                "description": spec.description,
                "required": spec.ui_required,
                "present": matched is not None,
                "fileName": matched.original_filename if matched else spec.canonical_filename,
                "relPath": matched.rel_path if matched else "",
                "size": matched.file_size if matched else 0,
                "modified": matched.uploaded_at.isoformat() if matched else "",
            }
        )

    manpower_units: List[Dict[str, Any]] = []
    for unit_name, slot_code in MANPOWER_UNIT_TO_SLOT.items():
        cnt = len(by_slot.get(slot_code) or [])
        manpower_units.append({"unit": unit_name, "count": cnt, "present": cnt > 0})

    update_period_stats(safe_ym)

    return {
        "period_ym": safe_ym,
        "period_label": format_period_label(safe_ym),
        "folder": _period_storage_label(safe_ym),
        "standard_inputs": standard_inputs,
        "manpower_units": manpower_units,
        "db_summary": get_period_db_summary(safe_ym),
        "periods": list_all_periods(),
        "files": files_list,
    }


# ============================================================================
# PER-PERIOD LIVE INTERACTIVE CRUD (4M Deviations, Callouts, Manpower HR)
# ============================================================================
def get_deviations_list(period_ym: str) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    return [d.to_frontend_dict() for d in Deviation4M.objects.filter(period_ym=safe_ym)]


def get_callouts_list(period_ym: str) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    return [c.to_frontend_dict() for c in DashboardCallout.objects.filter(period_ym=safe_ym)]


def get_manpower_actions_map(period_ym: str) -> Dict[str, Dict[str, str]]:
    safe_ym = normalize_period_ym(period_ym)
    return {
        m.emp_uid: {
            "hr_status": m.hr_status or "",
            "supervisor_action": m.supervisor_action or "",
        }
        for m in ManpowerAction.objects.filter(period_ym=safe_ym)
    }


def _store_generated_workbook_in_minio(
    period_ym: str,
    file_slot: str,
    rel_path: str,
    xlsx_bytes: bytes,
    sheet_names: List[str],
    row_count: int,
    user=None,
) -> InputFileUpload:
    storage = get_mis_storage()
    filename = os.path.basename(rel_path)
    obj_key = build_object_key(period_ym, file_slot, filename, is_generated=True)
    stored = storage.put_bytes(
        object_key=obj_key,
        raw_bytes=xlsx_bytes,
        content_type=guess_excel_content_type(filename),
    )
    digest = hashlib.sha256(xlsx_bytes).hexdigest()

    InputFileUpload.objects.filter(
        period_ym=period_ym, file_slot=file_slot, is_active=True
    ).update(is_active=False)
    return InputFileUpload.objects.create(
        period_ym=period_ym,
        file_slot=file_slot,
        subfolder="",
        rel_path=rel_path,
        original_filename=filename,
        storage_backend=stored.backend,
        minio_bucket=stored.bucket,
        minio_object_key=stored.object_key,
        file_size=stored.size,
        sha256=digest,
        sheet_names=sheet_names,
        row_count=row_count,
        is_active=True,
        is_generated=True,
        uploaded_by=_auth_user_or_none(user),
        notes="System-generated workbook",
    )


def sync_4m_deviations_to_minio(period_ym: str, user=None) -> Optional[InputFileUpload]:
    safe_ym = normalize_period_ym(period_ym)
    rows = get_deviations_list(safe_ym)
    xlsx_bytes = write_sheets_of_dicts_to_xlsx_bytes(
        [("4M_Deviations", rows, DEVIATION_COLS)]
    )
    return _store_generated_workbook_in_minio(
        period_ym=safe_ym,
        file_slot=GENERATED_SLOT_4M_LOG,
        rel_path=GENERATED_4M_REL_PATH,
        xlsx_bytes=xlsx_bytes,
        sheet_names=["4M_Deviations"],
        row_count=len(rows),
        user=user,
    )


def import_deviations_from_parsed_workbook(
    wb_dict: Dict[str, Any], period_ym: str, user=None
) -> int:
    safe_ym = normalize_period_ym(period_ym)
    sheet_names = wb_dict.get("SheetNames") or []
    if not sheet_names:
        return 0
    aoa = (wb_dict.get("Sheets") or {}).get(sheet_names[0]) or []
    if not aoa:
        return 0
    _, rows = aoa_to_objects(aoa, 0)
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")
    imported = 0
    actor = _auth_user_or_none(user)

    for idx, r in enumerate(rows):
        entry_id = str(r.get("Entry_ID") or r.get("Key") or f"IMPORT_{idx + 1}").strip()
        mf = str(r.get("Mini Factory") or "").strip()
        key = str(r.get("Key") or (f"MF::{mf}::ALL" if mf else "")).strip()
        if not key and not mf:
            continue
        Deviation4M.objects.update_or_create(
            period_ym=safe_ym,
            entry_id=entry_id,
            defaults={
                "key": key,
                "level": str(r.get("Level") or "PART").strip(),
                "mini_factory": mf,
                "product_number": str(r.get("Product Number") or "ALL").strip(),
                "product_name": str(r.get("Product Name") or "").strip(),
                "category_4m": str(r.get("4M Category") or "Machine").strip(),
                "issues": str(r.get("Issues") or "").strip(),
                "action_taken": str(r.get("Action Taken") or "").strip(),
                "responsible": str(r.get("Responsible") or "").strip(),
                "target_date": str(r.get("Target Date") or "").strip(),
                "recoverable": str(r.get("Recoverable") or "Yes").strip(),
                "escalation": str(r.get("Escalation") or "None").strip(),
                "status": str(r.get("Status") or "Open").strip(),
                "updated_at_display": str(r.get("Updated At") or now_str).strip(),
                "updated_by": actor,
            },
        )
        imported += 1
    return imported


@transaction.atomic
def save_4m_deviation(
    entry: Dict[str, Any],
    period_ym: Optional[str] = None,
    user=None,
    actor: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym or entry.get("period"))
    register_period(safe_ym, user=user)
    key = str(entry.get("Key") or "").strip()
    if not key:
        return {"ok": False, "error": "Missing record Key"}

    ts_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    entry_id = str(entry.get("Entry_ID") or "").strip() or f"DEV_{ts_ms}"
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")

    existing = Deviation4M.objects.filter(period_ym=safe_ym, entry_id=entry_id).first()
    actor_role = str((actor or {}).get("role") or "")
    actor_name = str((actor or {}).get("full_name") or (user.get_username() if user else "") or "")

    shift_val = str(entry.get("Shift") or (existing.shift if existing else "ALL") or "ALL").strip().upper()
    if shift_val not in {"A", "B", "C", "ALL"}:
        shift_val = "ALL"

    default_wf = "PENDING_SUPERVISOR" if actor_role == "TEAM_LEADER" else "PENDING_MF_MANAGER"
    if actor_role == "TEAM_LEADER":
        wf_status = "PENDING_SUPERVISOR"
    else:
        wf_status = str(
            entry.get("Workflow_Status")
            or (existing.workflow_status if existing else default_wf)
            or default_wf
        ).strip()

    entry_date_val = str(
        entry.get("Entry_Date")
        or (existing.entry_date if existing else "")
        or get_plant_today_iso()
    ).strip()

    mf_manager_by = (
        actor_name
        if actor_role == "MF_MANAGER"
        else (existing.mf_manager_by if existing else "")
    )
    mf_manager_remark = (
        str(entry.get("MF_Manager_Remark") or "").strip()
        if entry.get("MF_Manager_Remark") is not None
        else (existing.mf_manager_remark if existing else "")
    )

    obj, _ = Deviation4M.objects.update_or_create(
        period_ym=safe_ym,
        entry_id=entry_id,
        defaults={
            "key": key,
            "level": str(entry.get("Level") or "PART").strip(),
            "mini_factory": str(entry.get("Mini Factory") or "").strip(),
            "product_number": str(entry.get("Product Number") or "").strip(),
            "product_name": str(entry.get("Product Name") or "").strip(),
            "category_4m": str(entry.get("4M Category") or "Machine").strip(),
            "issues": str(entry.get("Issues") or "").strip(),
            "action_taken": str(entry.get("Action Taken") or "").strip(),
            "responsible": str(entry.get("Responsible") or "").strip(),
            "target_date": str(entry.get("Target Date") or "").strip(),
            "recoverable": str(entry.get("Recoverable") or "Yes").strip(),
            "escalation": str(entry.get("Escalation") or "None").strip(),
            "status": str(entry.get("Status") or "Open").strip(),
            "updated_at_display": now_str,
            "updated_by": _auth_user_or_none(user),
            "shift": shift_val,
            "entry_date": entry_date_val,
            "workflow_status": wf_status,
            "created_by": (existing.created_by if existing and existing.created_by else actor_name),
            "created_by_role": (existing.created_by_role if existing and existing.created_by_role else actor_role),
            "supervisor_by": existing.supervisor_by if existing else "",
            "supervisor_remark": existing.supervisor_remark if existing else "",
            "coordinator_decision": existing.coordinator_decision if existing else "",
            "coordinator_by": existing.coordinator_by if existing else "",
            "coordinator_remark": existing.coordinator_remark if existing else "",
            "mf_manager_by": mf_manager_by,
            "mf_manager_remark": mf_manager_remark,
            "plant_head_by": existing.plant_head_by if existing else "",
            "plant_head_remark": existing.plant_head_remark if existing else "",
            "op_head_by": existing.op_head_by if existing else "",
            "op_head_remark": existing.op_head_remark if existing else "",
        },
    )

    if actor:
        record_workflow_audit(
            period_ym=safe_ym,
            item_type="DEVIATION_4M",
            item_key=obj.entry_id,
            entry_date=obj.entry_date,
            mf=obj.mini_factory,
            shift=obj.shift,
            part=obj.product_number,
            from_status=existing.workflow_status if existing else "NEW",
            to_status=obj.workflow_status,
            action="UPDATED_4M" if existing else "CREATED_4M",
            actor_username=str(actor.get("username") or ""),
            actor_name=actor_name,
            actor_role=actor_role,
            remark=f"{obj.category_4m}: {obj.issues[:140]}",
        )

    try:
        sync_4m_deviations_to_minio(safe_ym, user=user)
    except Exception:
        pass
    return {"ok": True, "record": obj.to_frontend_dict()}


@transaction.atomic
def delete_4m_deviation(
    entry_id: str, period_ym: Optional[str] = None, user=None
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    cleaned = str(entry_id or "").strip()
    if cleaned:
        Deviation4M.objects.filter(period_ym=safe_ym, entry_id=cleaned).delete()
        try:
            sync_4m_deviations_to_minio(safe_ym, user=user)
        except Exception:
            pass
    return {"ok": True}


@transaction.atomic
def save_callout_note(
    payload: Dict[str, Any], period_ym: Optional[str] = None, user=None
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym or payload.get("period"))
    register_period(safe_ym, user=user)
    ts_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    cid = str(payload.get("id") or f"CO_{ts_ms}").strip()
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    DashboardCallout.objects.update_or_create(
        period_ym=safe_ym,
        callout_id=cid,
        defaults={
            "section": str(payload.get("section") or "chart-deu-plant").strip(),
            "mf": str(payload.get("mf") or "ALL").strip(),
            "line": str(payload.get("line") or "ALL").strip(),
            "date": str(payload.get("date") or "").strip(),
            "text": str(payload.get("text") or "").strip(),
            "created_at_iso": now_iso,
            "created_by": _auth_user_or_none(user),
        },
    )
    return {"ok": True, "id": cid}


@transaction.atomic
def delete_callout_note(callout_id: str, period_ym: Optional[str] = None) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    cleaned = str(callout_id or "").strip()
    if cleaned:
        DashboardCallout.objects.filter(period_ym=safe_ym, callout_id=cleaned).delete()
    return {"ok": True}


_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_ALLOWED_SHIFTS = {"A", "B", "C"}


def _clean_non_neg(val: Any) -> float:
    try:
        num = float(val or 0.0)
    except (TypeError, ValueError):
        return 0.0
    if not (num >= 0):
        return 0.0
    return round(num, 2)


def record_workflow_audit(
    *,
    period_ym: str,
    item_type: str,
    item_key: str,
    entry_date: str,
    mf: str,
    shift: str,
    part: str,
    from_status: str,
    to_status: str,
    action: str,
    actor_username: str,
    actor_name: str,
    actor_role: str,
    remark: str,
) -> WorkflowAuditLog:
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    ts_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    aud_id = f"AUD_{ts_ms}_{uuid.uuid4().hex[:6]}"
    return WorkflowAuditLog.objects.create(
        id=aud_id,
        period_ym=normalize_period_ym(period_ym),
        item_type=item_type,
        item_key=item_key,
        entry_date=entry_date,
        mf=mf,
        shift=shift,
        part=part,
        from_status=from_status,
        to_status=to_status,
        action=action,
        actor_username=actor_username,
        actor_name=actor_name,
        actor_role=actor_role,
        remark=str(remark or "")[:500],
        created_at_iso=now_iso,
    )


def get_daily_plan_entries_list(period_ym: str) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    return [r.to_frontend_dict() for r in DailyPlanEntry.objects.filter(period_ym=safe_ym)]


def get_shift_actuals_list(period_ym: str) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    return [r.to_frontend_dict() for r in ShiftActualEntry.objects.filter(period_ym=safe_ym)]


def get_workflow_audit_log_list(period_ym: str, limit: int = 250) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    safe_lim = max(1, min(1000, int(limit or 250)))
    return [
        r.to_frontend_dict()
        for r in WorkflowAuditLog.objects.filter(period_ym=safe_ym)[:safe_lim]
    ]


def load_merged_production_plan_rows(
    period_ym: str, bundle: Optional[WorkbookBundle] = None
) -> List[Dict[str, Any]]:
    safe_ym = normalize_period_ym(period_ym)
    wb_bundle = bundle or load_active_workbook_bundle(safe_ym)
    plan_wb = wb_bundle.singletons.get("prod_plan")
    excel_rows = read_all_production_plan_sheets(plan_wb) if plan_wb else []
    manual_rows = get_daily_plan_entries_list(safe_ym)
    return merge_production_plan_rows(excel_rows, manual_rows)


def export_merged_plan_rows_to_storage(
    all_rows: Sequence[Dict[str, Any]],
    period_ym: str,
    user=None,
) -> Optional[InputFileUpload]:
    """
    Build `Production Plan.xlsx` from merged planner rows, upload to MinIO,
    and update active `InputFileUpload` + `ParsedWorkbookData` for `prod_plan`.
    """
    safe_ym = normalize_period_ym(period_ym)
    if not all_rows:
        return None

    by_mf: Dict[str, List[Dict[str, Any]]] = {}
    for r in all_rows:
        mf = str(r.get("mf") or "MF1").strip()
        by_mf.setdefault(mf, []).append(
            {
                "Date": str(r.get("date") or ""),
                "Mini Factory": mf,
                "Line": str(r.get("line") or mf),
                "Product Number": str(r.get("part") or ""),
                "Product Name": str(r.get("name") or r.get("part") or ""),
                "A": _clean_non_neg(r.get("shift_a")),
                "B": _clean_non_neg(r.get("shift_b")),
                "C": _clean_non_neg(r.get("shift_c")),
                "Total": _clean_non_neg(r.get("plan_qty")),
            }
        )

    cols = ["Date", "Mini Factory", "Line", "Product Number", "Product Name", "A", "B", "C", "Total"]
    sheet_order = ["MF1", "MF2", "MF3", "Machining"]
    ordered_mfs = [m for m in sheet_order if by_mf.get(m)] + [
        m for m in sorted(by_mf.keys()) if m not in sheet_order and by_mf.get(m)
    ]
    sheets_spec = []
    for mf_name in ordered_mfs:
        rows_sorted = sorted(
            by_mf[mf_name],
            key=lambda item: (str(item.get("Date") or ""), str(item.get("Product Number") or "")),
        )
        sheets_spec.append((mf_name[:31], rows_sorted, cols))

    if not sheets_spec:
        return None

    xlsx_bytes = write_sheets_of_dicts_to_xlsx_bytes(sheets_spec)
    wb_dict, row_count = parse_workbook_bytes(xlsx_bytes, "Production Plan.xlsx")
    digest = hashlib.sha256(xlsx_bytes).hexdigest()

    storage = get_mis_storage()
    obj_key = build_object_key(safe_ym, "prod_plan", "Production Plan.xlsx", is_generated=False)
    stored_ref = storage.put_bytes(
        object_key=obj_key,
        raw_bytes=xlsx_bytes,
        content_type=guess_excel_content_type("Production Plan.xlsx"),
    )

    InputFileUpload.objects.filter(
        period_ym=safe_ym, file_slot="prod_plan", is_active=True, is_generated=False
    ).update(is_active=False)

    upload_rec = InputFileUpload.objects.create(
        period_ym=safe_ym,
        file_slot="prod_plan",
        subfolder="",
        rel_path="Production Plan.xlsx",
        original_filename="Production Plan.xlsx",
        storage_backend=stored_ref.backend,
        minio_bucket=stored_ref.bucket,
        minio_object_key=stored_ref.object_key,
        file_size=stored_ref.size,
        sha256=digest,
        sheet_names=wb_dict.get("SheetNames") or [],
        row_count=row_count,
        is_active=True,
        is_generated=False,
        uploaded_by=_auth_user_or_none(user),
        notes="Synced from Production Planner UI",
    )
    ParsedWorkbookData.objects.create(
        upload=upload_rec,
        period_ym=safe_ym,
        file_slot="prod_plan",
        rel_path="Production Plan.xlsx",
        sheets_aoa=wb_dict,
    )
    return upload_rec


@transaction.atomic
def save_daily_plan_entries(
    rows: Sequence[Dict[str, Any]],
    period_ym: Optional[str] = None,
    source: str = "MANUAL",
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    saved_count = 0

    for r in rows:
        date_val = str(r.get("date") or "").strip()
        mf_val = str(r.get("mf") or "").strip()
        part_val = str(r.get("part") or "").strip()
        if not _ISO_DATE_RE.match(date_val) or not mf_val or not part_val:
            continue

        s_a = _clean_non_neg(r.get("shift_a"))
        s_b = _clean_non_neg(r.get("shift_b"))
        s_c = _clean_non_neg(r.get("shift_c"))
        sum_shift = round(s_a + s_b + s_c, 2)
        explicit_tot = _clean_non_neg(r.get("total_qty") if r.get("total_qty") is not None else r.get("plan_qty"))
        total = sum_shift if sum_shift > 0 else explicit_tot
        plan_key = f"{date_val}::{mf_val}::{part_val}"

        DailyPlanEntry.objects.update_or_create(
            period_ym=safe_ym,
            plan_key=plan_key,
            defaults={
                "date": date_val,
                "mf": mf_val,
                "line": str(r.get("line") or mf_val).strip(),
                "part": part_val,
                "name": str(r.get("name") or part_val).strip(),
                "shift_a": s_a,
                "shift_b": s_b,
                "shift_c": s_c,
                "total_qty": total,
                "source": source,
                "updated_at_iso": now_iso,
            },
        )
        saved_count += 1

    merged = load_merged_production_plan_rows(safe_ym)
    export_merged_plan_rows_to_storage(merged, safe_ym, user=user)
    payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym, user=user, update_crm_db=True)
    return {"ok": True, "saved_count": saved_count, "updated_at": now_iso, "payload": payload}


@transaction.atomic
def delete_daily_plan_entry(
    date_val: str,
    mf_val: str,
    part_val: str,
    period_ym: Optional[str] = None,
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)
    d_clean = str(date_val or "").strip()
    m_clean = str(mf_val or "").strip()
    p_clean = str(part_val or "").strip()

    existing_merged = load_merged_production_plan_rows(safe_ym)
    plan_key = f"{d_clean}::{m_clean}::{p_clean}"
    DailyPlanEntry.objects.filter(period_ym=safe_ym, plan_key=plan_key).delete()

    remaining = [
        r
        for r in existing_merged
        if not (
            str(r.get("date") or "") == d_clean
            and str(r.get("mf") or "").lower() == m_clean.lower()
            and str(r.get("part") or "").lower() == p_clean.lower()
        )
    ]
    export_merged_plan_rows_to_storage(remaining, safe_ym, user=user)
    payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym, user=user, update_crm_db=True)
    return {"ok": True, "payload": payload}


@transaction.atomic
def import_uploaded_production_plan_to_db(
    raw_bytes: bytes,
    filename: str,
    period_ym: Optional[str] = None,
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)

    ingest_uploaded_excel_files(
        [(filename or "Production Plan.xlsx", raw_bytes)],
        period_ym=safe_ym,
        user=user,
        recompute=False,
    )
    bundle = load_active_workbook_bundle(safe_ym)
    plan_wb = bundle.singletons.get("prod_plan")
    excel_rows = read_all_production_plan_sheets(plan_wb) if plan_wb else []

    DailyPlanEntry.objects.filter(period_ym=safe_ym).delete()
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    imported_count = 0
    for pr in excel_rows:
        date_val = str(pr.get("date") or "").strip()
        mf_val = str(pr.get("mf") or "").strip()
        part_val = str(pr.get("part") or "").strip()
        if not _ISO_DATE_RE.match(date_val) or not mf_val or not part_val:
            continue
        plan_key = f"{date_val}::{mf_val}::{part_val}"
        DailyPlanEntry.objects.update_or_create(
            period_ym=safe_ym,
            plan_key=plan_key,
            defaults={
                "date": date_val,
                "mf": mf_val,
                "line": str(pr.get("line") or mf_val).strip(),
                "part": part_val,
                "name": str(pr.get("name") or part_val).strip(),
                "shift_a": _clean_non_neg(pr.get("shift_a")),
                "shift_b": _clean_non_neg(pr.get("shift_b")),
                "shift_c": _clean_non_neg(pr.get("shift_c")),
                "total_qty": _clean_non_neg(pr.get("plan_qty")),
                "source": "EXCEL",
                "updated_at_iso": now_iso,
            },
        )
        imported_count += 1

    payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym, user=user, update_crm_db=True)
    return {"ok": True, "imported_count": imported_count, "payload": payload}


@transaction.atomic
def save_shift_actuals(
    entries: Sequence[Dict[str, Any]],
    period_ym: Optional[str] = None,
    actor: Optional[Dict[str, Any]] = None,
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    today_iso = get_plant_today_iso()

    saved_count = 0
    skipped_locked = 0
    skipped_past_day = 0
    actor_role = str((actor or {}).get("role") or "")
    actor_username = str((actor or {}).get("username") or "")
    actor_full_name = str((actor or {}).get("full_name") or "")
    editable_statuses = {"", "PENDING_SUPERVISOR", "RETURNED_TO_TL", "REJECTED_BY_COORDINATOR"}

    for e in entries:
        date_val = str(e.get("date") or "").strip()
        mf_val = str(e.get("mf") or "").strip()
        part_val = str(e.get("part") or "").strip()
        shift_val = str(e.get("shift") or "").strip().upper()
        if not _ISO_DATE_RE.match(date_val) or not mf_val or not part_val or shift_val not in _ALLOWED_SHIFTS:
            continue

        if actor_role == "TEAM_LEADER" and date_val != today_iso:
            skipped_past_day += 1
            continue

        entry_key = f"{date_val}::{mf_val}::{part_val}::{shift_val}"
        prev = ShiftActualEntry.objects.filter(period_ym=safe_ym, entry_key=entry_key).first()

        if actor_role == "TEAM_LEADER" and prev and (prev.workflow_status or "") not in editable_statuses:
            skipped_locked += 1
            continue

        next_status = prev.workflow_status if prev and prev.workflow_status else "PENDING_SUPERVISOR"
        if not prev or actor_role == "TEAM_LEADER":
            next_status = "PENDING_SUPERVISOR"

        plan_qty = _clean_non_neg(e.get("plan_qty"))
        actual_qty = _clean_non_neg(e.get("actual_qty"))
        scrap_qty = _clean_non_neg(e.get("scrap_qty"))
        dt_mins = _clean_non_neg(e.get("downtime_mins"))
        is_unplanned = 1 if (bool(e.get("is_unplanned")) or (prev and prev.is_unplanned) or plan_qty <= 0) else 0
        created_on_date = str((prev.created_on_date if prev and prev.created_on_date else "") or today_iso)

        tl_name = str(e.get("team_leader") or actor_full_name or (prev.team_leader if prev else "") or "").strip()[:80]
        submitter = actor_username or (prev.submitted_by if prev else "") or tl_name
        rem_text = str(e.get("remarks") or "").strip()[:500]

        ShiftActualEntry.objects.update_or_create(
            period_ym=safe_ym,
            entry_key=entry_key,
            defaults={
                "date": date_val,
                "mf": mf_val,
                "line": str(e.get("line") or mf_val).strip(),
                "part": part_val,
                "name": str(e.get("name") or part_val).strip(),
                "shift": shift_val,
                "plan_qty": plan_qty,
                "actual_qty": actual_qty,
                "scrap_qty": scrap_qty,
                "downtime_mins": dt_mins,
                "team_leader": tl_name,
                "remarks": rem_text,
                "updated_at_iso": now_iso,
                "workflow_status": next_status,
                "submitted_by": submitter,
                "is_unplanned": is_unplanned,
                "created_on_date": created_on_date,
            },
        )

        if actor:
            tag = " [Unplanned Part]" if is_unplanned else ""
            if prev:
                change_note = f"TL Qty: {_clean_non_neg(prev.actual_qty)} -> {actual_qty} (Plan: {plan_qty}){tag}"
            else:
                change_note = f"TL Qty: {actual_qty} (Plan: {plan_qty}){tag}"
            if rem_text:
                change_note = f"{change_note} | {rem_text}"
            record_workflow_audit(
                period_ym=safe_ym,
                item_type="SHIFT_ACTUAL",
                item_key=entry_key,
                entry_date=date_val,
                mf=mf_val,
                shift=shift_val,
                part=part_val,
                from_status=prev.workflow_status if prev else "NEW",
                to_status=next_status,
                action=(
                    "EDITED_SHIFT_ENTRY"
                    if prev
                    else ("ADDED_UNPLANNED_ENTRY" if is_unplanned else "SUBMITTED_SHIFT_ENTRY")
                ),
                actor_username=actor_username,
                actor_name=actor_full_name,
                actor_role=actor_role,
                remark=change_note[:500],
            )
        saved_count += 1

    if saved_count > 0:
        recompute_dashboard_snapshot(period_ym=safe_ym, user=user, update_crm_db=False)
    else:
        update_period_stats(safe_ym)
    return {
        "ok": True,
        "saved_count": saved_count,
        "skipped_locked": skipped_locked,
        "skipped_past_day": skipped_past_day,
        "server_today": today_iso,
        "updated_at": now_iso,
    }


@transaction.atomic
def apply_workflow_transition(
    *,
    item_type: str,
    item_key: str,
    action: str,
    remark: str,
    actor: Dict[str, Any],
    period_ym: str,
    mf_4m_update: Optional[Dict[str, Any]] = None,
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    now_short = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")

    clean_key = str(item_key or "").strip()
    clean_action = str(action or "").strip().upper()
    clean_remark = str(remark or "").strip()[:500]
    actor_role = str(actor.get("role") or "").upper()
    actor_name = str(actor.get("full_name") or actor.get("username") or "")
    actor_username = str(actor.get("username") or "")
    assigned_mf = str(actor.get("assigned_mf") or "ALL")
    assigned_shift = str(actor.get("assigned_shift") or "ALL")

    if not clean_key:
        return {"ok": False, "error": "Missing item key."}

    if item_type == "SHIFT_ACTUAL":
        row = ShiftActualEntry.objects.filter(period_ym=safe_ym, entry_key=clean_key).first()
        if not row:
            return {"ok": False, "error": "Shift entry not found."}

        from_status = str(row.workflow_status or "PENDING_SUPERVISOR")
        to_status = ""

        if actor_role == "SHIFT_SUPERVISOR":
            if not shift_matches(assigned_shift, row.shift):
                return {"ok": False, "error": f"You can only verify Shift {assigned_shift} entries."}
            if clean_action == "VERIFY":
                to_status = "PENDING_COORDINATOR"
            elif clean_action == "RETURN":
                to_status = "RETURNED_TO_TL"
            else:
                return {"ok": False, "error": "Shift Supervisor can only VERIFY or RETURN shift entries."}
            row.workflow_status = to_status
            row.supervisor_by = actor_name
            row.supervisor_at = now_iso
            row.supervisor_remark = clean_remark
        elif actor_role == "PRODUCTION_COORDINATOR":
            if not mf_matches(assigned_mf, row.mf):
                return {"ok": False, "error": f"You can only accept/reject entries for {assigned_mf}."}
            if clean_action == "ACCEPT":
                to_status = "PENDING_MF_MANAGER"
            elif clean_action == "REJECT":
                to_status = "REJECTED_BY_COORDINATOR"
            else:
                return {"ok": False, "error": "Production Coordinator can only ACCEPT or REJECT entries."}
            row.workflow_status = to_status
            row.coordinator_by = actor_name
            row.coordinator_at = now_iso
            row.coordinator_decision = clean_action
            row.coordinator_remark = clean_remark
        elif actor_role == "MF_MANAGER":
            if not mf_matches(assigned_mf, row.mf):
                return {"ok": False, "error": f"You can only manage entries for {assigned_mf}."}
            if clean_action == "APPROVE_ESCALATE":
                to_status = "PENDING_PLANT_HEAD"
            elif clean_action == "RETURN":
                to_status = "PENDING_COORDINATOR"
            else:
                return {"ok": False, "error": "Mini Factory Manager can APPROVE_ESCALATE or RETURN entries."}
            row.workflow_status = to_status
            row.mf_manager_by = actor_name
            row.mf_manager_at = now_iso
            row.mf_manager_remark = clean_remark
        elif actor_role == "PLANT_HEAD":
            if clean_action == "APPROVE_TO_OP_HEAD":
                to_status = "PENDING_OPERATION_HEAD"
            elif clean_action == "FINAL_APPROVE":
                to_status = "APPROVED_OPERATION_HEAD"
            elif clean_action == "RETURN":
                to_status = "PENDING_MF_MANAGER"
            else:
                return {"ok": False, "error": "Plant Head can APPROVE_TO_OP_HEAD, FINAL_APPROVE, or RETURN."}
            row.workflow_status = to_status
            row.plant_head_by = actor_name
            row.plant_head_at = now_iso
            row.plant_head_remark = clean_remark
        elif actor_role == "OPERATION_HEAD":
            if clean_action == "FINAL_APPROVE":
                to_status = "APPROVED_OPERATION_HEAD"
            elif clean_action == "RETURN":
                to_status = "PENDING_PLANT_HEAD"
            else:
                return {"ok": False, "error": "Operation Head can FINAL_APPROVE or RETURN."}
            row.workflow_status = to_status
            row.op_head_by = actor_name
            row.op_head_at = now_iso
            row.op_head_remark = clean_remark
        else:
            return {"ok": False, "error": "Your role cannot approve workflow items."}

        row.updated_at_iso = now_iso
        row.save()
        record_workflow_audit(
            period_ym=safe_ym,
            item_type="SHIFT_ACTUAL",
            item_key=clean_key,
            entry_date=row.date,
            mf=row.mf,
            shift=row.shift,
            part=row.part,
            from_status=from_status,
            to_status=to_status,
            action=clean_action,
            actor_username=actor_username,
            actor_name=actor_name,
            actor_role=actor_role,
            remark=clean_remark,
        )
        return {"ok": True, "from_status": from_status, "to_status": to_status}

    # item_type == "DEVIATION_4M"
    dev = Deviation4M.objects.filter(period_ym=safe_ym, entry_id=clean_key).first()
    if not dev:
        return {"ok": False, "error": "4M Deviation record not found."}

    from_status = str(dev.workflow_status or "PENDING_MF_MANAGER")
    to_status = ""

    if actor_role == "SHIFT_SUPERVISOR":
        if dev.shift and dev.shift != "ALL" and not shift_matches(assigned_shift, dev.shift):
            return {"ok": False, "error": f"You can only verify Shift {assigned_shift} 4M issues."}
        if clean_action == "VERIFY":
            to_status = "PENDING_COORDINATOR"
        elif clean_action == "RETURN":
            to_status = "RETURNED_TO_TL"
        else:
            return {"ok": False, "error": "Shift Supervisor can only VERIFY or RETURN."}
        dev.workflow_status = to_status
        dev.supervisor_by = actor_name
        dev.supervisor_remark = clean_remark
    elif actor_role == "PRODUCTION_COORDINATOR":
        if not mf_matches(assigned_mf, dev.mini_factory):
            return {"ok": False, "error": f"You can only accept/reject deviations for {assigned_mf}."}
        if clean_action == "ACCEPT":
            to_status = "PENDING_MF_MANAGER"
        elif clean_action == "REJECT":
            to_status = "REJECTED_BY_COORDINATOR"
        else:
            return {"ok": False, "error": "Production Coordinator can only ACCEPT or REJECT deviations."}
        dev.workflow_status = to_status
        dev.coordinator_decision = clean_action
        dev.coordinator_by = actor_name
        dev.coordinator_remark = clean_remark
    elif actor_role == "MF_MANAGER":
        if not mf_matches(assigned_mf, dev.mini_factory):
            return {"ok": False, "error": f"You can only manage 4M deviations for {assigned_mf}."}
        if clean_action == "APPROVE_ESCALATE":
            to_status = "PENDING_PLANT_HEAD"
        elif clean_action == "RETURN":
            to_status = "PENDING_COORDINATOR"
        else:
            return {"ok": False, "error": "Mini Factory Manager can APPROVE_ESCALATE or RETURN."}

        u = mf_4m_update or {}
        dev.workflow_status = to_status
        dev.category_4m = str(u.get("category_4m") or dev.category_4m or "Machine").strip()
        if u.get("issues") is not None:
            dev.issues = str(u.get("issues")).strip()
        if u.get("action_taken") is not None:
            dev.action_taken = str(u.get("action_taken")).strip()
        if u.get("responsible") is not None:
            dev.responsible = str(u.get("responsible")).strip()
        if u.get("target_date") is not None:
            dev.target_date = str(u.get("target_date")).strip()
        dev.recoverable = str(u.get("recoverable") or dev.recoverable or "Yes").strip()
        dev.escalation = str(u.get("escalation") or dev.escalation or "None").strip()
        dev.status = str(u.get("status") or dev.status or "Open").strip()
        dev.mf_manager_by = actor_name
        dev.mf_manager_remark = clean_remark
    elif actor_role == "PLANT_HEAD":
        if clean_action == "APPROVE_TO_OP_HEAD":
            to_status = "PENDING_OPERATION_HEAD"
        elif clean_action == "FINAL_APPROVE":
            to_status = "APPROVED_OPERATION_HEAD"
        elif clean_action == "RETURN":
            to_status = "PENDING_MF_MANAGER"
        else:
            return {"ok": False, "error": "Plant Head can APPROVE_TO_OP_HEAD, FINAL_APPROVE, or RETURN."}
        dev.workflow_status = to_status
        dev.plant_head_by = actor_name
        dev.plant_head_remark = clean_remark
    elif actor_role == "OPERATION_HEAD":
        if clean_action == "FINAL_APPROVE":
            to_status = "APPROVED_OPERATION_HEAD"
        elif clean_action == "RETURN":
            to_status = "PENDING_PLANT_HEAD"
        else:
            return {"ok": False, "error": "Operation Head can FINAL_APPROVE or RETURN."}
        dev.workflow_status = to_status
        dev.op_head_by = actor_name
        dev.op_head_remark = clean_remark
    else:
        return {"ok": False, "error": "Your role cannot perform workflow actions on 4M deviations."}

    dev.updated_at_display = now_short
    dev.updated_by = _auth_user_or_none(user)
    dev.save()

    record_workflow_audit(
        period_ym=safe_ym,
        item_type="DEVIATION_4M",
        item_key=clean_key,
        entry_date=dev.entry_date or "",
        mf=dev.mini_factory or "",
        shift=dev.shift or "ALL",
        part=dev.product_number or "",
        from_status=from_status,
        to_status=to_status,
        action=clean_action,
        actor_username=actor_username,
        actor_name=actor_name,
        actor_role=actor_role,
        remark=clean_remark,
    )
    try:
        sync_4m_deviations_to_minio(safe_ym, user=user)
    except Exception:
        pass
    return {"ok": True, "from_status": from_status, "to_status": to_status}


def apply_bulk_workflow_transitions(
    *,
    items: Sequence[Dict[str, str]],
    action: str,
    remark: str,
    actor: Dict[str, Any],
    period_ym: str,
    user=None,
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    updated_count = 0
    failed_count = 0
    errors: List[str] = []

    for it in items:
        res = apply_workflow_transition(
            item_type=str(it.get("item_type") or "").upper(),
            item_key=str(it.get("item_key") or ""),
            action=action,
            remark=remark,
            actor=actor,
            period_ym=safe_ym,
            user=user,
        )
        if res.get("ok"):
            updated_count += 1
        else:
            failed_count += 1
            if res.get("error"):
                errors.append(str(res["error"]))

    return {
        "ok": updated_count > 0,
        "updated_count": updated_count,
        "failed_count": failed_count,
        "errors": errors[:10],
    }


@transaction.atomic
def save_manpower_action(
    payload: Dict[str, Any], period_ym: Optional[str] = None, user=None
) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym or payload.get("period"))
    register_period(safe_ym, user=user)
    uid = str(payload.get("emp_uid") or payload.get("emp_key") or "").strip()
    if not uid:
        return {"ok": False, "error": "Missing emp_uid / emp_key"}

    existing = ManpowerAction.objects.filter(period_ym=safe_ym, emp_uid=uid).first()
    hr_status = (
        str(payload["hr_status"])
        if "hr_status" in payload and payload["hr_status"] is not None
        else (existing.hr_status if existing else "")
    )
    sup_action = (
        str(payload["supervisor_action"])
        if "supervisor_action" in payload and payload["supervisor_action"] is not None
        else (existing.supervisor_action if existing else "")
    )
    parts = uid.split("::", 1)
    default_unit = parts[0] if parts and parts[0] else "MF1"
    default_emp_no = parts[1] if len(parts) > 1 else ""

    unit = str(payload.get("unit") or (existing.unit if existing else default_unit))
    emp_no = str(payload.get("emp_no") or (existing.emp_no if existing else default_emp_no))

    ManpowerAction.objects.update_or_create(
        period_ym=safe_ym,
        emp_uid=uid,
        defaults={
            "unit": unit,
            "emp_no": emp_no,
            "hr_status": hr_status,
            "supervisor_action": sup_action,
            "updated_by": _auth_user_or_none(user),
        },
    )
    return {"ok": True}


# ============================================================================
# BUNDLE LOADER + CRM ROLLOVER DB PERSISTENCE + SNAPSHOT RECOMPUTE + UPLOAD
# ============================================================================
def load_active_workbook_bundle(period_ym: str) -> WorkbookBundle:
    safe_ym = normalize_period_ym(period_ym)
    bundle = WorkbookBundle()
    active_qs = (
        ParsedWorkbookData.objects.select_related("upload")
        .filter(period_ym=safe_ym, upload__is_active=True, upload__is_generated=False)
        .order_by("rel_path")
    )

    for pd_row in active_qs:
        slot = pd_row.file_slot
        spec = SLOT_MAP.get(slot)
        if spec and not spec.is_singleton:
            folder_lbl = os.path.basename(os.path.dirname(pd_row.rel_path)) or slot.replace(
                "manpower_", ""
            ).upper()
            fname = os.path.basename(pd_row.rel_path)
            bundle.attendance_files.append((folder_lbl, fname, pd_row.sheets_aoa))
        else:
            bundle.singletons[slot] = pd_row.sheets_aoa

    return bundle


def compute_and_store_crm_rollover(
    period_ym: str,
    ref_date_iso: Optional[str] = None,
    user=None,
    bundle: Optional[WorkbookBundle] = None,
) -> Optional[Dict[str, Any]]:
    """
    Compute CRM Weekly Rollover and store output directly in PostgreSQL `CrmRolloverOutput`
    (no `CRM_Weekly_Rollover_Plan.xlsx` file generated on disk).
    """
    safe_ym = normalize_period_ym(period_ym)
    wb_bundle = bundle or load_active_workbook_bundle(safe_ym)
    res = compute_crm_rollover_data(wb_bundle, period_ym=safe_ym, ref_date_iso=ref_date_iso)
    if res is None:
        return None

    saved, _ = CrmRolloverOutput.objects.update_or_create(
        period_ym=safe_ym,
        defaults={
            "ref_date": res["ref_date"],
            "active_week": res["active_week"],
            "row_count": len(res["rows"]),
            "meta_json": res["meta"],
            "summary_rows_json": res["rows"],
            "daily_plan_rows_json": res["daily_rows"],
            "updated_by": _auth_user_or_none(user),
        },
    )
    update_period_stats(safe_ym)
    return {
        "meta": res["meta"],
        "rows": res["rows"],
        "stored_in_db": True,
        "updated_at": saved.updated_at.isoformat() if saved.updated_at else "",
    }


@transaction.atomic
def recompute_dashboard_snapshot(
    period_ym: Optional[str] = None,
    ref_date_iso: Optional[str] = None,
    user=None,
    update_crm_db: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    acquire_pg_recompute_lock()
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym, user=user)

    bundle = load_active_workbook_bundle(safe_ym)
    default_fallback = str(getattr(settings, "MIS_DEFAULT_REF_DATE", ""))
    rollover_res: Optional[Dict[str, Any]] = None

    if update_crm_db:
        rollover_res = compute_and_store_crm_rollover(
            safe_ym, ref_date_iso=ref_date_iso or default_fallback or None, user=user, bundle=bundle
        )

    deviations = get_deviations_list(safe_ym)
    callouts = get_callouts_list(safe_ym)
    mp_actions = get_manpower_actions_map(safe_ym)
    merged_plan_rows = load_merged_production_plan_rows(safe_ym, bundle=bundle)
    tl_actuals = get_shift_actuals_list(safe_ym)
    audit_log = get_workflow_audit_log_list(safe_ym)

    payload = build_strict_data(
        bundle=bundle,
        deviations=deviations,
        callouts=callouts,
        mp_actions_map=mp_actions,
        period_ym=safe_ym,
        period_label=format_period_label(safe_ym),
        input_dir_label=_period_storage_label(safe_ym),
        default_fallback_date=default_fallback,
        merged_plan_rows=merged_plan_rows,
        team_leader_actuals=tl_actuals,
        workflow_audit_log=audit_log,
    )

    DashboardSnapshot.objects.update_or_create(
        period_ym=safe_ym,
        defaults={
            "payload": payload,
            "default_ref_date": str(payload.get("meta", {}).get("default_ref_date") or ""),
            "products_count": len(payload.get("products") or []),
            "deviations_count": len(payload.get("deviations") or []),
            "triggered_by": _auth_user_or_none(user),
        },
    )
    update_period_stats(safe_ym)
    payload["meta"]["db_summary"] = get_period_db_summary(safe_ym)
    payload["meta"]["periods"] = list_all_periods()
    return payload, rollover_res


def get_live_dashboard_payload(period_ym: Optional[str] = None) -> Dict[str, Any]:
    safe_ym = normalize_period_ym(period_ym)
    register_period(safe_ym)
    snap = DashboardSnapshot.objects.filter(period_ym=safe_ym).first()
    if snap and snap.payload:
        payload = copy.deepcopy(snap.payload)
    else:
        payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym)
        return payload

    raw_devs = get_deviations_list(safe_ym)
    payload["deviations"] = [d for d in raw_devs if is_valid_mf(d.get("Mini Factory"))]
    payload["callouts"] = get_callouts_list(safe_ym)
    payload["team_leader_actuals"] = get_shift_actuals_list(safe_ym)
    payload["workflow_audit_log"] = get_workflow_audit_log_list(safe_ym)

    mp_actions = get_manpower_actions_map(safe_ym)
    payload["manpower_actions"] = mp_actions
    mp_block = payload.get("manpower")
    if isinstance(mp_block, dict) and isinstance(mp_block.get("employees"), list):
        for emp in mp_block["employees"]:
            act = mp_actions.get(emp.get("uid", ""))
            if act:
                emp["hr_status"] = act["hr_status"]
                emp["supervisor_action"] = act["supervisor_action"]
            else:
                emp["hr_status"] = ""
                emp["supervisor_action"] = ""

    payload.setdefault("meta", {})
    payload["meta"]["period_ym"] = safe_ym
    payload["meta"]["period_label"] = format_period_label(safe_ym)
    payload["meta"]["server_today"] = get_plant_today_iso()
    payload["meta"]["db_summary"] = get_period_db_summary(safe_ym)
    payload["meta"]["periods"] = list_all_periods()
    return payload


def ingest_uploaded_excel_files(
    files_with_bytes: Sequence[Tuple[str, bytes]],
    period_ym: Optional[str] = None,
    rel_paths: Optional[Sequence[str]] = None,
    raw_subfolder: str = "",
    user=None,
    recompute: bool = True,
) -> Tuple[
    List[InputFileUpload],
    List[Dict[str, str]],
    List[Dict[str, str]],
    Optional[Dict[str, Any]],
]:
    """
    Period-scoped validated upload pipeline:
    1. Match each `(original_name, rel_path, raw_subfolder)` against required inputs;
       unrecognized files in a folder upload are placed into `skipped_files`.
    2. Parse & schema-validate EVERY matched workbook in memory BEFORE mutating anything.
    3. Store raw `.xlsx` files in MinIO under `periods/<period_ym>/...`.
    4. Atomically update active `InputFileUpload` + `ParsedWorkbookData` in PostgreSQL,
       store CRM Rollover in `CrmRolloverOutput`, and recompute `DashboardSnapshot`.
    """
    if not files_with_bytes:
        raise ValueError("No files uploaded.")

    safe_ym = normalize_period_ym(period_ym)
    prepared: List[
        Tuple[str, FileSlotSpec, str, str, str, bytes, str, Dict[str, Any], int]
    ] = []
    skipped_files: List[Dict[str, str]] = []

    for idx, (orig_name, raw_bytes) in enumerate(files_with_bytes):
        r_path = (rel_paths[idx] if (rel_paths and idx < len(rel_paths)) else "") or orig_name
        match = match_required_input_file(orig_name, rel_path=r_path, explicit_subfolder=raw_subfolder)
        if not match.matched or match.slot_spec is None:
            skipped_files.append(
                {
                    "original": os.path.basename((orig_name or r_path).replace("\\", "/")),
                    "reason": match.reason or "Filename does not match required input list",
                }
            )
            continue

        spec = match.slot_spec
        wb_dict, row_count = parse_workbook_bytes(raw_bytes, match.safe_name)
        validate_parsed_workbook_for_slot(wb_dict, spec, match.safe_name)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        prepared.append(
            (
                orig_name,
                spec,
                match.safe_name,
                match.rel_dest,
                match.category,
                raw_bytes,
                digest,
                wb_dict,
                row_count,
            )
        )

    if not prepared:
        reasons = "; ".join(f"{s['original']}: {s['reason']}" for s in skipped_files[:5])
        raise ValueError(f"No valid required Excel workbooks found ({reasons}).")

    storage = get_mis_storage()
    stored_items = []
    for (
        orig_name,
        spec,
        safe_name,
        rel_dest,
        category,
        raw_bytes,
        digest,
        wb_dict,
        row_count,
    ) in prepared:
        obj_key = build_object_key(safe_ym, spec.slot, safe_name, is_generated=False)
        stored_ref = storage.put_bytes(
            object_key=obj_key,
            raw_bytes=raw_bytes,
            content_type=guess_excel_content_type(safe_name),
        )
        stored_items.append(
            (orig_name, spec, safe_name, rel_dest, category, stored_ref, digest, wb_dict, row_count)
        )

    created_uploads: List[InputFileUpload] = []
    matched_saved: List[Dict[str, str]] = []
    payload: Optional[Dict[str, Any]] = None
    actor = _auth_user_or_none(user)

    with transaction.atomic():
        acquire_pg_recompute_lock()
        register_period(safe_ym, user=user)

        for (
            orig_name,
            spec,
            safe_name,
            rel_dest,
            category,
            stored_ref,
            digest,
            wb_dict,
            row_count,
        ) in stored_items:
            if spec.is_singleton:
                InputFileUpload.objects.filter(
                    period_ym=safe_ym, file_slot=spec.slot, is_active=True, is_generated=False
                ).update(is_active=False)
            else:
                InputFileUpload.objects.filter(
                    period_ym=safe_ym, file_slot=spec.slot, rel_path=rel_dest, is_active=True
                ).update(is_active=False)

            upload_rec = InputFileUpload.objects.create(
                period_ym=safe_ym,
                file_slot=spec.slot,
                subfolder=spec.canonical_subfolder,
                rel_path=rel_dest,
                original_filename=safe_name,
                storage_backend=stored_ref.backend,
                minio_bucket=stored_ref.bucket,
                minio_object_key=stored_ref.object_key,
                file_size=stored_ref.size,
                sha256=digest,
                sheet_names=wb_dict.get("SheetNames") or [],
                row_count=row_count,
                is_active=True,
                is_generated=False,
                uploaded_by=actor,
            )
            ParsedWorkbookData.objects.create(
                upload=upload_rec,
                period_ym=safe_ym,
                file_slot=spec.slot,
                rel_path=rel_dest,
                sheets_aoa=wb_dict,
            )
            if spec.slot == "deviation_log":
                import_deviations_from_parsed_workbook(wb_dict, safe_ym, user=user)
                sync_4m_deviations_to_minio(safe_ym, user=user)

            created_uploads.append(upload_rec)
            matched_saved.append(
                {
                    "id": str(upload_rec.id),
                    "slot": spec.slot,
                    "original": orig_name,
                    "savedAs": rel_dest,
                    "relPath": rel_dest,
                    "category": category,
                }
            )

        if recompute:
            payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym, user=user)
        else:
            update_period_stats(safe_ym)

    return created_uploads, matched_saved, skipped_files, payload


@transaction.atomic
def rollback_to_upload_version(upload_rec: InputFileUpload, user=None) -> Dict[str, Any]:
    acquire_pg_recompute_lock()
    if upload_rec.is_generated:
        raise ValueError("Generated output workbooks cannot be rolled back directly.")

    safe_ym = normalize_period_ym(upload_rec.period_ym)
    spec = SLOT_MAP.get(upload_rec.file_slot)
    if not hasattr(upload_rec, "parsed_data"):
        storage = get_mis_storage()
        raw_bytes = storage.get_bytes(
            object_key=upload_rec.minio_object_key,
            bucket=upload_rec.minio_bucket or None,
            backend_override=upload_rec.storage_backend,
        )
        wb_dict, _ = parse_workbook_bytes(raw_bytes, upload_rec.original_filename)
        ParsedWorkbookData.objects.create(
            upload=upload_rec,
            period_ym=safe_ym,
            file_slot=upload_rec.file_slot,
            rel_path=upload_rec.rel_path,
            sheets_aoa=wb_dict,
        )

    if spec and spec.is_singleton:
        InputFileUpload.objects.filter(
            period_ym=safe_ym, file_slot=upload_rec.file_slot, is_active=True, is_generated=False
        ).update(is_active=False)
    else:
        InputFileUpload.objects.filter(
            period_ym=safe_ym,
            file_slot=upload_rec.file_slot,
            rel_path=upload_rec.rel_path,
            is_active=True,
        ).update(is_active=False)

    upload_rec.is_active = True
    upload_rec.save(update_fields=["is_active"])

    payload, _ = recompute_dashboard_snapshot(period_ym=safe_ym, user=user)
    return payload
