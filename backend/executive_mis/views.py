"""
HTTP API views preserving the exact URL & JSON contract expected by the unchanged
React frontend (`src/dashboardEngine.ts`), backed by PostgreSQL + MinIO + Django RBAC.
"""
from __future__ import annotations

import json
import os
from functools import wraps
from typing import Any, Callable, Dict, List, Tuple

from django.conf import settings
from django.http import HttpRequest, HttpResponse, JsonResponse
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_GET, require_POST

from .constants import (
    FileSlotSpec,
    GENERATED_CRM_REL_PATH,
    GENERATED_SLOT_CRM_ROLLOVER,
    resolve_upload_slot_and_rel_path,
)
from .engine import MissingRequiredInputError, generate_crm_rollover_workbook
from .models import InputFileUpload
from .permissions import (
    check_action_permission,
    check_read_access,
    check_upload_slots_access,
    get_user_permissions_summary,
)
from .services import (
    delete_4m_deviation,
    delete_callout_note,
    get_deviations_list,
    get_live_dashboard_payload,
    ingest_uploaded_excel_files,
    load_active_workbook_bundle,
    recompute_dashboard_snapshot,
    save_4m_deviation,
    save_callout_note,
    save_manpower_action,
)
from .storage import get_mis_storage, guess_excel_content_type


def mis_csrf_policy(view_func: Callable) -> Callable:
    """
    Conditionally exempts SPA API POST views from Django's CSRF token check when
    `MIS_REQUIRE_CSRF = False` (default, since the unchanged React frontend uses
    `fetch()` without an `X-CSRFToken` header), while still enforcing Django session
    authentication and `auth.Group` / `auth.Permission` checks.
    """
    exempt_view = csrf_exempt(view_func)

    @wraps(view_func)
    def _wrapped(request: HttpRequest, *args, **kwargs):
        if bool(getattr(settings, "MIS_REQUIRE_CSRF", False)):
            return view_func(request, *args, **kwargs)
        return exempt_view(request, *args, **kwargs)

    return _wrapped


def _parse_json_body(request: HttpRequest) -> Dict[str, Any]:
    if not request.body:
        return {}
    try:
        data = json.loads(request.body.decode("utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def _excel_attachment_response(raw_bytes: bytes, download_filename: str) -> HttpResponse:
    safe_name = os.path.basename(download_filename) or "download.xlsx"
    resp = HttpResponse(raw_bytes, content_type=guess_excel_content_type(safe_name))
    resp["Content-Disposition"] = f'attachment; filename="{safe_name}"'
    resp["Content-Length"] = str(len(raw_bytes))
    return resp


# 1. Unified Dashboard Payload from PostgreSQL Snapshot + Live 4M / Callouts / HR tables
@require_GET
def api_data(request: HttpRequest) -> JsonResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        payload = get_live_dashboard_payload()
        return JsonResponse(payload)
    except MissingRequiredInputError as exc:
        return JsonResponse({"error": str(exc)}, status=503)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to build strict data payload"},
            status=500,
        )


# 2. 4M Deviation & Escalation Register CRUD (PostgreSQL + MinIO Excel mirror)
@mis_csrf_policy
@require_POST
def api_save_4m(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request, "manage_4m_deviations", "add or edit 4M deviations"
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        result = save_4m_deviation(body, user=request.user)
        if not result.get("ok"):
            return JsonResponse(result, status=400)
        return JsonResponse({**result, "deviations": get_deviations_list()})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error saving 4M entry"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_delete_4m(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request, "manage_4m_deviations", "delete 4M deviations"
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        entry_id = str(body.get("Entry_ID") or "").strip()
        result = delete_4m_deviation(entry_id, user=request.user)
        return JsonResponse({**result, "deviations": get_deviations_list()})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error deleting 4M entry"},
            status=500,
        )


# 3. Dashboard Callout Notes CRUD (PostgreSQL)
@mis_csrf_policy
@require_POST
def api_save_callout(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request, "manage_callouts", "add or edit dashboard callout notes"
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        result = save_callout_note(body, user=request.user)
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error saving callout"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_delete_callout(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request, "manage_callouts", "delete dashboard callout notes"
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        cid = str(body.get("id") or "").strip()
        result = delete_callout_note(cid)
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error deleting callout"},
            status=500,
        )


# 4. Manpower Chronic Absenteeism HR / Supervisor Action CRUD (PostgreSQL)
@mis_csrf_policy
@require_POST
def api_save_manpower_action(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request,
        "manage_manpower_actions",
        "update HR status or supervisor action",
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        result = save_manpower_action(body, user=request.user)
        status_code = 200 if result.get("ok") else 400
        return JsonResponse(result, status=status_code)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error saving manpower action"},
            status=500,
        )


# 5. Run CRM Weekly Rollover Engine & Download CRM_Weekly_Rollover_Plan.xlsx
@mis_csrf_policy
@require_POST
def api_crm_run_rollover(request: HttpRequest) -> JsonResponse:
    denied = check_action_permission(
        request,
        "run_crm_rollover",
        "rebuild CRM rollover plan",
        fallback_codenames=("upload_crm", "upload_mb51", "upload_all_mis_files"),
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        ref_date = str(
            body.get("ref_date")
            or getattr(settings, "MIS_DEFAULT_REF_DATE", "")
        ).strip() or None
        payload, rollover_res = recompute_dashboard_snapshot(
            ref_date_iso=ref_date, user=request.user, regenerate_crm_xlsx=True
        )
        return JsonResponse({"ok": True, "rollover": rollover_res, "payload": payload})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to run CRM rollover engine"},
            status=500,
        )


@require_GET
def api_crm_download_xlsx(request: HttpRequest) -> HttpResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        rec = InputFileUpload.objects.filter(
            file_slot=GENERATED_SLOT_CRM_ROLLOVER, is_active=True
        ).first()
        storage = get_mis_storage()
        if rec:
            raw_bytes = storage.get_bytes(
                object_key=rec.minio_object_key,
                bucket=rec.minio_bucket or None,
                backend_override=rec.storage_backend,
            )
            return _excel_attachment_response(raw_bytes, GENERATED_CRM_REL_PATH)

        bundle = load_active_workbook_bundle()
        _, xlsx_bytes = generate_crm_rollover_workbook(bundle)
        if not xlsx_bytes:
            return JsonResponse(
                {"error": "CRM, Calendar, and MB51 workbooks are required to generate CRM rollover XLSX."},
                status=404,
            )
        return _excel_attachment_response(xlsx_bytes, GENERATED_CRM_REL_PATH)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to download workbook"},
            status=500,
        )


# 6. Unified /Input Folder Management API (MinIO + PostgreSQL Metadata)
@require_GET
def api_input_files(request: HttpRequest) -> JsonResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        storage = get_mis_storage()
        folder_lbl = (
            f"MinIO://{storage.bucket} (PostgreSQL)"
            if storage.backend == "minio"
            else "/Input (Local Storage + PostgreSQL)"
        )
        active_files = (
            InputFileUpload.objects.select_related("uploaded_by")
            .filter(is_active=True)
            .order_by("rel_path")
        )
        file_list: List[Dict[str, Any]] = []
        for f in active_files:
            iso = f.uploaded_at.isoformat()
            file_list.append(
                {
                    # Return `rel_path` as `name` so nested files like
                    # `Manpower Data/MF1/MF1_Attendance_Dec2026.xlsx` display their
                    # relative path AND download cleanly via `?name=...`
                    "name": f.rel_path,
                    "relPath": f.rel_path,
                    "slot": f.file_slot,
                    "size": f.file_size,
                    "updatedAt": iso,
                    "modified": iso,
                    "category": f.subfolder or "Root Input Folder",
                    "uploadedBy": f.uploaded_by.get_username() if f.uploaded_by else "system",
                }
            )
        return JsonResponse({"folder": folder_lbl, "files": file_list})
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to list Input files"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_upload_input_files(request: HttpRequest) -> JsonResponse:
    try:
        raw_subfolder = str(request.POST.get("subfolder") or "").strip()
        uploaded_files = request.FILES.getlist("files")
        if not uploaded_files:
            return JsonResponse({"ok": False, "error": "No files provided."}, status=400)
        if len(uploaded_files) > 20:
            return JsonResponse(
                {"ok": False, "error": "Maximum 20 files allowed per upload."},
                status=400,
            )

        max_bytes = 25 * 1024 * 1024
        resolved_slots: List[Tuple[str, FileSlotSpec]] = []
        files_with_bytes: List[Tuple[str, bytes]] = []

        for uf in uploaded_files:
            if uf.size and uf.size > max_bytes:
                return JsonResponse(
                    {"ok": False, "error": f"File '{uf.name}' exceeds 25 MB limit."},
                    status=400,
                )
            spec, safe_name, _rel_path = resolve_upload_slot_and_rel_path(
                uf.name, raw_subfolder
            )
            resolved_slots.append((safe_name, spec))
            files_with_bytes.append((uf.name, uf.read()))

        # Enforce per-file-slot Django Group / Permission checks BEFORE writing anything
        denied = check_upload_slots_access(request, resolved_slots)
        if denied:
            return denied

        created_recs, payload = ingest_uploaded_excel_files(
            files_with_bytes=files_with_bytes,
            raw_subfolder=raw_subfolder,
            user=request.user,
            recompute=True,
        )
        return JsonResponse(
            {
                "ok": True,
                "uploaded": [
                    {
                        "id": str(r.id),
                        "slot": r.file_slot,
                        "relPath": r.rel_path,
                        "size": r.file_size,
                    }
                    for r in created_recs
                ],
                "payload": payload,
            }
        )
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to process uploaded input files"},
            status=500,
        )


@require_GET
def api_download_input_file(request: HttpRequest) -> HttpResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        rel_query = str(
            request.GET.get("path") or request.GET.get("name") or ""
        ).strip().replace("\\", "/").lstrip("/")
        if not rel_query or ".." in rel_query.split("/"):
            return HttpResponse("Missing or invalid path query", status=400)

        rec = (
            InputFileUpload.objects.filter(rel_path__iexact=rel_query, is_active=True).first()
            or InputFileUpload.objects.filter(
                original_filename__iexact=os.path.basename(rel_query), is_active=True
            ).first()
        )
        if not rec:
            return HttpResponse("File not found", status=404)

        storage = get_mis_storage()
        raw_bytes = storage.get_bytes(
            object_key=rec.minio_object_key,
            bucket=rec.minio_bucket or None,
            backend_override=rec.storage_backend,
        )
        return _excel_attachment_response(raw_bytes, os.path.basename(rec.rel_path))
    except FileNotFoundError:
        return HttpResponse("File object not found in storage", status=404)
    except Exception as exc:
        return HttpResponse(str(exc) or "Error downloading file", status=500)


# 7. Role & File-Upload Permission Introspection Endpoint (handy for monolith / UI)
@require_GET
def api_me_permissions(request: HttpRequest) -> JsonResponse:
    return JsonResponse(get_user_permissions_summary(request.user))
