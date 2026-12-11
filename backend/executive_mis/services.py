"""
Transactional upload, MinIO persistence, PostgreSQL advisory locking, synchronous
dashboard snapshot recomputation, 4M/Callout/HR CRUD, and version rollback services.
"""
from __future__ import annotations

import copy
import datetime as dt
import hashlib
import os
from typing import Any, Dict, List, Optional, Sequence, Tuple

from django.conf import settings
from django.db import connection, transaction

from .constants import (
    DEVIATION_COLS,
    GENERATED_4M_REL_PATH,
    GENERATED_CRM_REL_PATH,
    GENERATED_SLOT_4M_LOG,
    GENERATED_SLOT_CRM_ROLLOVER,
    SLOT_MAP,
    FileSlotSpec,
    resolve_upload_slot_and_rel_path,
)
from .engine import (
    MissingRequiredInputError,
    WorkbookBundle,
    aoa_to_objects,
    build_strict_data,
    generate_crm_rollover_workbook,
    is_valid_mf,
)
from .excel_io import (
    parse_workbook_bytes,
    validate_parsed_workbook_for_slot,
    write_sheets_of_dicts_to_xlsx_bytes,
)
from .models import (
    DashboardCallout,
    DashboardSnapshot,
    Deviation4M,
    InputFileUpload,
    ManpowerAction,
    ParsedWorkbookData,
)
from .storage import build_object_key, get_mis_storage, guess_excel_content_type

# Arbitrary fixed 32-bit int lock ID for PostgreSQL `pg_advisory_xact_lock`
PG_MIS_RECOMPUTE_LOCK_ID = 847291045


def acquire_pg_recompute_lock() -> None:
    """Serialize concurrent uploads/recomputes across Gunicorn/Waitress workers on PostgreSQL."""
    if connection.vendor == "postgresql":
        with connection.cursor() as cursor:
            cursor.execute("SELECT pg_advisory_xact_lock(%s)", [PG_MIS_RECOMPUTE_LOCK_ID])


def _auth_user_or_none(user) -> Any:
    if user and getattr(user, "is_authenticated", False):
        return user
    return None


# ============================================================================
# LIVE INTERACTIVE CRUD (4M Deviations, Callouts, Manpower HR/Supervisor)
# ============================================================================
def get_deviations_list() -> List[Dict[str, Any]]:
    return [d.to_frontend_dict() for d in Deviation4M.objects.all()]


def get_callouts_list() -> List[Dict[str, Any]]:
    return [c.to_frontend_dict() for c in DashboardCallout.objects.all()]


def get_manpower_actions_map() -> Dict[str, Dict[str, str]]:
    return {
        m.emp_uid: {
            "hr_status": m.hr_status or "",
            "supervisor_action": m.supervisor_action or "",
        }
        for m in ManpowerAction.objects.all()
    }


def _store_generated_workbook_in_minio(
    file_slot: str,
    rel_path: str,
    xlsx_bytes: bytes,
    sheet_names: List[str],
    row_count: int,
    user=None,
) -> InputFileUpload:
    storage = get_mis_storage()
    filename = os.path.basename(rel_path)
    obj_key = build_object_key(file_slot, filename, is_generated=True)
    stored = storage.put_bytes(
        object_key=obj_key,
        raw_bytes=xlsx_bytes,
        content_type=guess_excel_content_type(filename),
    )
    digest = hashlib.sha256(xlsx_bytes).hexdigest()

    InputFileUpload.objects.filter(file_slot=file_slot, is_active=True).update(is_active=False)
    rec = InputFileUpload.objects.create(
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
    return rec


def sync_4m_deviations_to_minio(user=None) -> Optional[InputFileUpload]:
    """Export current PostgreSQL `Deviation4M` rows to `Executive_4M_Deviation_Log.xlsx` in MinIO."""
    rows = get_deviations_list()
    xlsx_bytes = write_sheets_of_dicts_to_xlsx_bytes(
        [("4M_Deviations", rows, DEVIATION_COLS)]
    )
    return _store_generated_workbook_in_minio(
        file_slot=GENERATED_SLOT_4M_LOG,
        rel_path=GENERATED_4M_REL_PATH,
        xlsx_bytes=xlsx_bytes,
        sheet_names=["4M_Deviations"],
        row_count=len(rows),
        user=user,
    )


def import_deviations_from_parsed_workbook(wb_dict: Dict[str, Any], user=None) -> int:
    """Import rows from an uploaded `Executive_4M_Deviation_Log.xlsx` into PostgreSQL `Deviation4M`."""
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
def save_4m_deviation(entry: Dict[str, Any], user=None) -> Dict[str, Any]:
    key = str(entry.get("Key") or "").strip()
    if not key:
        return {"ok": False, "error": "Missing record Key"}

    ts_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    entry_id = str(entry.get("Entry_ID") or "").strip() or f"DEV_{ts_ms}"
    now_str = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M")

    obj, _ = Deviation4M.objects.update_or_create(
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
        },
    )
    try:
        sync_4m_deviations_to_minio(user=user)
    except Exception:
        pass
    return {"ok": True, "record": obj.to_frontend_dict()}


@transaction.atomic
def delete_4m_deviation(entry_id: str, user=None) -> Dict[str, Any]:
    cleaned = str(entry_id or "").strip()
    if cleaned:
        Deviation4M.objects.filter(entry_id=cleaned).delete()
        try:
            sync_4m_deviations_to_minio(user=user)
        except Exception:
            pass
    return {"ok": True}


@transaction.atomic
def save_callout_note(payload: Dict[str, Any], user=None) -> Dict[str, Any]:
    ts_ms = int(dt.datetime.now(dt.timezone.utc).timestamp() * 1000)
    cid = str(payload.get("id") or f"CO_{ts_ms}").strip()
    now_iso = dt.datetime.now(dt.timezone.utc).isoformat().replace("+00:00", "Z")
    DashboardCallout.objects.update_or_create(
        id=cid,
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
def delete_callout_note(callout_id: str) -> Dict[str, Any]:
    cleaned = str(callout_id or "").strip()
    if cleaned:
        DashboardCallout.objects.filter(id=cleaned).delete()
    return {"ok": True}


@transaction.atomic
def save_manpower_action(payload: Dict[str, Any], user=None) -> Dict[str, Any]:
    uid = str(payload.get("emp_uid") or payload.get("emp_key") or "").strip()
    if not uid:
        return {"ok": False, "error": "Missing emp_uid / emp_key"}

    existing = ManpowerAction.objects.filter(emp_uid=uid).first()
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
# BUNDLE LOADER + SYNCHRONOUS SNAPSHOT RECOMPUTE + UPLOAD & ROLLBACK
# ============================================================================
def load_active_workbook_bundle() -> WorkbookBundle:
    """Load all active parsed workbooks from PostgreSQL `ParsedWorkbookData`."""
    bundle = WorkbookBundle()
    active_qs = (
        ParsedWorkbookData.objects.select_related("upload")
        .filter(upload__is_active=True, upload__is_generated=False)
        .order_by("rel_path")
    )

    for pd_row in active_qs:
        slot = pd_row.file_slot
        spec = SLOT_MAP.get(slot)
        if spec and not spec.is_singleton:
            # Attendance unit file: e.g. rel_path = "Manpower Data/MF1/MF1_Attendance_Dec2026.xlsx"
            folder_lbl = os.path.basename(os.path.dirname(pd_row.rel_path)) or slot.replace(
                "manpower_", ""
            ).upper()
            fname = os.path.basename(pd_row.rel_path)
            bundle.attendance_files.append((folder_lbl, fname, pd_row.sheets_aoa))
        else:
            bundle.singletons[slot] = pd_row.sheets_aoa

    return bundle


@transaction.atomic
def recompute_dashboard_snapshot(
    ref_date_iso: Optional[str] = None,
    user=None,
    regenerate_crm_xlsx: bool = True,
) -> Tuple[Dict[str, Any], Optional[Dict[str, Any]]]:
    """
    Synchronously rebuild `CRM_Weekly_Rollover_Plan.xlsx` (stored in MinIO) and
    `DashboardSnapshot.payload` (stored in PostgreSQL) under a PostgreSQL advisory lock.
    """
    acquire_pg_recompute_lock()

    bundle = load_active_workbook_bundle()
    default_fallback = str(getattr(settings, "MIS_DEFAULT_REF_DATE", ""))
    rollover_res: Optional[Dict[str, Any]] = None

    if regenerate_crm_xlsx:
        rollover_res, crm_xlsx_bytes = generate_crm_rollover_workbook(
            bundle, ref_date_iso=ref_date_iso or default_fallback or None
        )
        if crm_xlsx_bytes is not None and rollover_res is not None:
            try:
                _store_generated_workbook_in_minio(
                    file_slot=GENERATED_SLOT_CRM_ROLLOVER,
                    rel_path=GENERATED_CRM_REL_PATH,
                    xlsx_bytes=crm_xlsx_bytes,
                    sheet_names=["Weekly_Rollover_Plan", "Daily_Distributed_Plan"],
                    row_count=len(rollover_res.get("rows") or []),
                    user=user,
                )
            except Exception:
                # Don't fail dashboard snapshot if generated rollover storage encounters a transient issue
                pass

    deviations = get_deviations_list()
    callouts = get_callouts_list()
    mp_actions = get_manpower_actions_map()

    payload = build_strict_data(
        bundle=bundle,
        deviations=deviations,
        callouts=callouts,
        mp_actions_map=mp_actions,
        input_dir_label="/Input",
        default_fallback_date=default_fallback,
    )

    DashboardSnapshot.objects.update_or_create(
        key="active",
        defaults={
            "payload": payload,
            "default_ref_date": str(payload.get("meta", {}).get("default_ref_date") or ""),
            "triggered_by": _auth_user_or_none(user),
        },
    )
    return payload, rollover_res


def get_live_dashboard_payload() -> Dict[str, Any]:
    """
    Return the precomputed `DashboardSnapshot.payload` merged with live PostgreSQL
    `Deviation4M`, `DashboardCallout`, and `ManpowerAction` tables in milliseconds.
    """
    snap = DashboardSnapshot.objects.filter(key="active").first()
    if snap and snap.payload:
        payload = copy.deepcopy(snap.payload)
    else:
        payload, _ = recompute_dashboard_snapshot()
        return payload

    raw_devs = get_deviations_list()
    payload["deviations"] = [d for d in raw_devs if is_valid_mf(d.get("Mini Factory"))]
    payload["callouts"] = get_callouts_list()

    mp_actions = get_manpower_actions_map()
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

    return payload


def ingest_uploaded_excel_files(
    files_with_bytes: Sequence[Tuple[str, bytes]],
    raw_subfolder: str = "",
    user=None,
    recompute: bool = True,
) -> Tuple[List[InputFileUpload], Optional[Dict[str, Any]]]:
    """
    Full validated upload pipeline:
    1. Map each `(filename, subfolder)` to its `FileSlotSpec` + canonical `rel_path`.
    2. Parse & schema-validate EVERY workbook in memory before mutating anything.
    3. Store raw `.xlsx` files in MinIO.
    4. Atomically update active `InputFileUpload` + `ParsedWorkbookData` in PostgreSQL
       and synchronously recompute `DashboardSnapshot` (when all 4 core files exist).
    """
    if not files_with_bytes:
        raise ValueError("No files uploaded.")

    prepared: List[
        Tuple[FileSlotSpec, str, str, bytes, str, Dict[str, Any], int]
    ] = []

    for orig_name, raw_bytes in files_with_bytes:
        spec, safe_name, rel_path = resolve_upload_slot_and_rel_path(orig_name, raw_subfolder)
        wb_dict, row_count = parse_workbook_bytes(raw_bytes, safe_name)
        validate_parsed_workbook_for_slot(wb_dict, spec, safe_name)
        digest = hashlib.sha256(raw_bytes).hexdigest()
        prepared.append((spec, safe_name, rel_path, raw_bytes, digest, wb_dict, row_count))

    storage = get_mis_storage()
    stored_items = []
    for spec, safe_name, rel_path, raw_bytes, digest, wb_dict, row_count in prepared:
        obj_key = build_object_key(spec.slot, safe_name, is_generated=False)
        stored_ref = storage.put_bytes(
            object_key=obj_key,
            raw_bytes=raw_bytes,
            content_type=guess_excel_content_type(safe_name),
        )
        stored_items.append(
            (spec, safe_name, rel_path, stored_ref, digest, wb_dict, row_count)
        )

    created_uploads: List[InputFileUpload] = []
    payload: Optional[Dict[str, Any]] = None
    actor = _auth_user_or_none(user)

    with transaction.atomic():
        acquire_pg_recompute_lock()

        for spec, safe_name, rel_path, stored_ref, digest, wb_dict, row_count in stored_items:
            if spec.is_singleton:
                InputFileUpload.objects.filter(
                    file_slot=spec.slot, is_active=True, is_generated=False
                ).update(is_active=False)
            else:
                InputFileUpload.objects.filter(
                    file_slot=spec.slot, rel_path=rel_path, is_active=True
                ).update(is_active=False)

            upload_rec = InputFileUpload.objects.create(
                file_slot=spec.slot,
                subfolder=spec.canonical_subfolder,
                rel_path=rel_path,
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
                file_slot=spec.slot,
                rel_path=rel_path,
                sheets_aoa=wb_dict,
            )
            if spec.slot == "deviation_log":
                import_deviations_from_parsed_workbook(wb_dict, user=user)
                sync_4m_deviations_to_minio(user=user)

            created_uploads.append(upload_rec)

        if recompute:
            payload, _ = recompute_dashboard_snapshot(user=user)

    return created_uploads, payload


@transaction.atomic
def rollback_to_upload_version(upload_rec: InputFileUpload, user=None) -> Dict[str, Any]:
    """
    1-click rollback to a previous `InputFileUpload` stored in MinIO:
    restores its `ParsedWorkbookData` from MinIO if needed, marks it `is_active=True`,
    deactivates newer versions for that slot, and recomputes `DashboardSnapshot`.
    """
    acquire_pg_recompute_lock()

    if upload_rec.is_generated:
        raise ValueError("Generated output workbooks cannot be rolled back directly.")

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
            file_slot=upload_rec.file_slot,
            rel_path=upload_rec.rel_path,
            sheets_aoa=wb_dict,
        )

    if spec and spec.is_singleton:
        InputFileUpload.objects.filter(
            file_slot=upload_rec.file_slot, is_active=True, is_generated=False
        ).update(is_active=False)
    else:
        InputFileUpload.objects.filter(
            file_slot=upload_rec.file_slot, rel_path=upload_rec.rel_path, is_active=True
        ).update(is_active=False)

    upload_rec.is_active = True
    upload_rec.save(update_fields=["is_active"])

    payload, _ = recompute_dashboard_snapshot(user=user)
    return payload
