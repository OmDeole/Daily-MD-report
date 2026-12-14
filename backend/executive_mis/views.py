"""
HTTP API views preserving 100% compatibility with the updated Multi-Year / Monthly
Period React frontend (`src/dashboardEngine.ts`), backed by PostgreSQL + MinIO + Django RBAC.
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
    GENERATED_CRM_REL_PATH,
    FileSlotSpec,
    get_default_period_ym,
    is_valid_period_ym,
    match_required_input_file,
    normalize_period_ym,
)
from .excel_io import write_sheets_of_dicts_to_xlsx_bytes
from .models import CrmRolloverOutput, InputFileUpload
from .permissions import (
    check_action_permission,
    check_period_create_access,
    check_read_access,
    check_upload_slots_access,
    get_user_permissions_summary,
)
from .services import (
    build_input_files_status,
    compute_and_store_crm_rollover,
    delete_4m_deviation,
    delete_callout_note,
    get_deviations_list,
    get_live_dashboard_payload,
    ingest_uploaded_excel_files,
    list_all_periods,
    recompute_dashboard_snapshot,
    register_period,
    save_4m_deviation,
    save_callout_note,
    save_manpower_action,
)
from .storage import get_mis_storage, guess_excel_content_type


def mis_csrf_policy(view_func: Callable) -> Callable:
    """
    Marks the view `csrf_exempt = True` for Django's `CsrfViewMiddleware.process_view`,
    and only runs Django's CSRF check manually when `MIS_REQUIRE_CSRF = True`.
    """

    @csrf_exempt
    @wraps(view_func)
    def _wrapped(request: HttpRequest, *args, **kwargs):
        if bool(getattr(settings, "MIS_REQUIRE_CSRF", False)):
            from django.middleware.csrf import CsrfViewMiddleware

            reason = CsrfViewMiddleware(lambda req: HttpResponse()).process_view(
                request, None, (), {}
            )
            if reason is not None:
                return JsonResponse(
                    {"ok": False, "error": "CSRF verification failed."}, status=403
                )
        return view_func(request, *args, **kwargs)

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


# 0. Multi-Year / Monthly Database Period Management
@require_GET
def api_periods(request: HttpRequest) -> JsonResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        periods = list_all_periods()
        return JsonResponse(
            {"ok": True, "default_period": get_default_period_ym(), "periods": periods}
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to list monthly databases"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_periods_create(request: HttpRequest) -> JsonResponse:
    denied = check_period_create_access(request)
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        raw_period = str(body.get("period") or "").strip()
        if not is_valid_period_ym(raw_period):
            return JsonResponse(
                {"ok": False, "error": "Invalid period format. Expected YYYY-MM."},
                status=400,
            )
        rec = register_period(raw_period, user=request.user)
        return JsonResponse(
            {
                "ok": True,
                "period": rec.to_frontend_dict(),
                "periods": list_all_periods(),
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to create monthly database"},
            status=500,
        )


# 1. Unified Dashboard Payload for selected Monthly Database (?period=YYYY-MM)
@require_GET
def api_data(request: HttpRequest) -> JsonResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        period_ym = normalize_period_ym(request.GET.get("period"))
        payload = get_live_dashboard_payload(period_ym=period_ym)
        return JsonResponse(payload)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to build strict data payload"},
            status=500,
        )


# 2. 4M Deviation & Escalation Register CRUD (Per-Month PostgreSQL + MinIO Excel mirror)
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        result = save_4m_deviation(body, period_ym=period_ym, user=request.user)
        if not result.get("ok"):
            return JsonResponse(result, status=400)
        return JsonResponse({**result, "deviations": get_deviations_list(period_ym)})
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        entry_id = str(body.get("Entry_ID") or "").strip()
        result = delete_4m_deviation(entry_id, period_ym=period_ym, user=request.user)
        return JsonResponse({**result, "deviations": get_deviations_list(period_ym)})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error deleting 4M entry"},
            status=500,
        )


# 3. Dashboard Callout Notes CRUD (Per-Month PostgreSQL)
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        result = save_callout_note(body, period_ym=period_ym, user=request.user)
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        cid = str(body.get("id") or "").strip()
        result = delete_callout_note(cid, period_ym=period_ym)
        return JsonResponse(result)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error deleting callout"},
            status=500,
        )


# 4. Manpower Chronic Absenteeism HR / Supervisor Action CRUD (Per-Month PostgreSQL)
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        result = save_manpower_action(body, period_ym=period_ym, user=request.user)
        status_code = 200 if result.get("ok") else 400
        return JsonResponse(result, status=status_code)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error saving manpower action"},
            status=500,
        )


# 5. Compute & Store CRM Weekly Rollover Output directly in PostgreSQL DB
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
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        ref_date = str(
            body.get("ref_date") or getattr(settings, "MIS_DEFAULT_REF_DATE", "")
        ).strip() or None
        payload, rollover_res = recompute_dashboard_snapshot(
            period_ym=period_ym,
            ref_date_iso=ref_date,
            user=request.user,
            update_crm_db=True,
        )
        return JsonResponse(
            {
                "ok": True,
                "stored_in_db": True,
                "rollover": rollover_res,
                "payload": payload,
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to store CRM rollover in database"},
            status=500,
        )


@require_GET
def api_crm_download_xlsx(request: HttpRequest) -> HttpResponse:
    """Optional on-the-fly XLSX export of stored `CrmRolloverOutput` if requested directly."""
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        period_ym = normalize_period_ym(request.GET.get("period"))
        crm_row = CrmRolloverOutput.objects.filter(period_ym=period_ym).first()
        if not crm_row:
            compute_and_store_crm_rollover(period_ym)
            crm_row = CrmRolloverOutput.objects.filter(period_ym=period_ym).first()
        if not crm_row:
            return JsonResponse(
                {"error": "CRM, Calendar, and MB51 workbooks are required to compute CRM rollover."},
                status=404,
            )
        xlsx_bytes = write_sheets_of_dicts_to_xlsx_bytes(
            [
                ("Weekly_Rollover_Plan", crm_row.summary_rows_json or [], None),
                ("Daily_Distributed_Plan", crm_row.daily_plan_rows_json or [], None),
            ]
        )
        return _excel_attachment_response(xlsx_bytes, GENERATED_CRM_REL_PATH)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to export CRM rollover workbook"},
            status=500,
        )


# 6. Per-Month Input Folder Status, Folder/Multi-File Upload, and Download API
@require_GET
def api_input_files(request: HttpRequest) -> JsonResponse:
    denied = check_read_access(request)
    if denied:
        return denied
    try:
        period_ym = normalize_period_ym(request.GET.get("period"))
        status = build_input_files_status(period_ym)
        return JsonResponse(status)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to list Input folder status"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_upload_input_files(request: HttpRequest) -> JsonResponse:
    try:
        period_ym = normalize_period_ym(
            request.POST.get("period") or request.GET.get("period")
        )
        raw_subfolder = str(request.POST.get("subfolder") or "").strip()
        rel_paths: List[str] = []
        raw_rel_json = request.POST.get("relPaths")
        if raw_rel_json:
            try:
                parsed_rels = json.loads(str(raw_rel_json))
                if isinstance(parsed_rels, list):
                    rel_paths = [str(p or "") for p in parsed_rels]
            except Exception:
                rel_paths = []

        uploaded_files = request.FILES.getlist("files")
        if not uploaded_files:
            return JsonResponse({"ok": False, "error": "No files provided."}, status=400)
        if len(uploaded_files) > 250:
            return JsonResponse(
                {"ok": False, "error": "Maximum 250 files allowed per folder upload."},
                status=400,
            )

        max_bytes = 30 * 1024 * 1024
        resolved_slots: List[Tuple[str, FileSlotSpec]] = []
        files_with_bytes: List[Tuple[str, bytes]] = []

        for idx, uf in enumerate(uploaded_files):
            if uf.size and uf.size > max_bytes:
                return JsonResponse(
                    {"ok": False, "error": f"File '{uf.name}' exceeds 30 MB limit."},
                    status=400,
                )
            r_path = (rel_paths[idx] if idx < len(rel_paths) else "") or uf.name
            match = match_required_input_file(
                uf.name, rel_path=r_path, explicit_subfolder=raw_subfolder
            )
            if match.matched and match.slot_spec is not None:
                resolved_slots.append((match.safe_name, match.slot_spec))
            files_with_bytes.append((uf.name, uf.read()))

        if not resolved_slots:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "No matching required Excel files found in upload.",
                },
                status=400,
            )

        # Enforce per-file-slot Django Group / Permission checks BEFORE writing anything
        denied = check_upload_slots_access(request, resolved_slots)
        if denied:
            return denied

        _created_recs, matched_saved, skipped_files, payload = ingest_uploaded_excel_files(
            files_with_bytes=files_with_bytes,
            period_ym=period_ym,
            rel_paths=rel_paths,
            raw_subfolder=raw_subfolder,
            user=request.user,
            recompute=True,
        )
        folder_status = build_input_files_status(period_ym)
        return JsonResponse(
            {
                "ok": True,
                "period_ym": period_ym,
                "uploaded_count": len(matched_saved),
                "skipped_count": len(skipped_files),
                "uploaded": matched_saved,
                "skipped": skipped_files,
                "folder_status": folder_status,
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
        period_ym = normalize_period_ym(request.GET.get("period"))
        rel_query = (
            str(request.GET.get("path") or request.GET.get("name") or "")
            .strip()
            .replace("\\", "/")
            .lstrip("/")
        )
        if not rel_query or ".." in rel_query.split("/"):
            return HttpResponse("Missing or invalid path query", status=400)

        rec = (
            InputFileUpload.objects.filter(
                period_ym=period_ym, rel_path__iexact=rel_query, is_active=True
            ).first()
            or InputFileUpload.objects.filter(
                period_ym=period_ym,
                original_filename__iexact=os.path.basename(rel_query),
                is_active=True,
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


# 7. Role & File-Upload Permission Introspection Endpoint
@require_GET
def api_me_permissions(request: HttpRequest) -> JsonResponse:
    return JsonResponse(get_user_permissions_summary(request.user))
