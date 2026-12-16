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

from .auth_service import (
    bootstrap_first_run_admin,
    create_user_account,
    get_auth_bootstrap_status,
    list_all_users,
    login_with_credentials,
    logout_current_session,
    update_user_account,
)
from .constants import (
    GENERATED_CRM_REL_PATH,
    FileSlotSpec,
    get_default_period_ym,
    is_valid_period_ym,
    match_required_input_file,
    mf_matches,
    normalize_period_ym,
    shift_matches,
)
from .engine import build_scoped_data_for_user
from .excel_io import write_sheets_of_dicts_to_xlsx_bytes
from .models import CrmRolloverOutput, InputFileUpload
from .permissions import (
    check_action_permission,
    check_period_create_access,
    check_plant_roles,
    check_read_access,
    check_upload_slots_access,
    get_request_actor,
    get_user_permissions_summary,
    is_auth_enforced,
)
from .services import (
    apply_bulk_workflow_transitions,
    apply_workflow_transition,
    build_input_files_status,
    compute_and_store_crm_rollover,
    delete_4m_deviation,
    delete_callout_note,
    delete_daily_plan_entry,
    get_deviations_list,
    get_live_dashboard_payload,
    get_shift_actuals_list,
    get_workflow_audit_log_list,
    import_uploaded_production_plan_to_db,
    ingest_uploaded_excel_files,
    list_all_periods,
    recompute_dashboard_snapshot,
    register_period,
    save_4m_deviation,
    save_callout_note,
    save_daily_plan_entries,
    save_manpower_action,
    save_shift_actuals,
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


# ============================================================================
# AUTHENTICATION & USER DIRECTORY MANAGEMENT APIs
# ============================================================================
@require_GET
def api_auth_status(request: HttpRequest) -> JsonResponse:
    return JsonResponse({"ok": True, **get_auth_bootstrap_status(request)})


@mis_csrf_policy
@require_POST
def api_auth_bootstrap(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json_body(request)
        res = bootstrap_first_run_admin(
            request=request,
            username=str(body.get("username") or ""),
            full_name=str(body.get("full_name") or ""),
            password=str(body.get("password") or ""),
            seed_plant_roles=bool(body.get("seed_plant_roles")),
            directory_password=(
                str(body.get("directory_password"))
                if body.get("directory_password") is not None
                else None
            ),
        )
        if not res.get("ok"):
            err = str(res.get("error") or "")
            status_code = 409 if "already initialized" in err else 400
            return JsonResponse(res, status=status_code)
        return JsonResponse(res)
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc) or "Bootstrap failed"}, status=500)


@mis_csrf_policy
@require_POST
def api_auth_login(request: HttpRequest) -> JsonResponse:
    try:
        body = _parse_json_body(request)
        res = login_with_credentials(
            request=request,
            username_raw=str(body.get("username") or ""),
            password_raw=str(body.get("password") or ""),
            login_shift_raw=str(body.get("shift")) if body.get("shift") is not None else None,
        )
        if not res.get("ok"):
            return JsonResponse(res, status=401)
        return JsonResponse(res)
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc) or "Login failed"}, status=500)


@require_GET
def api_auth_me(request: HttpRequest) -> JsonResponse:
    _, safe_user = get_request_actor(request)
    if safe_user is None:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=401)
    return JsonResponse({"ok": True, "user": safe_user})


@mis_csrf_policy
@require_POST
def api_auth_logout(request: HttpRequest) -> JsonResponse:
    logout_current_session(request)
    return JsonResponse({"ok": True})


@require_GET
def api_users_list(request: HttpRequest) -> JsonResponse:
    _, safe_user, denied = check_plant_roles(
        request, ("OPERATION_HEAD", "PLANT_HEAD"), "view users directory", require_actor=True
    )
    if denied:
        return denied
    return JsonResponse({"ok": True, "users": list_all_users()})


@mis_csrf_policy
@require_POST
def api_users_create(request: HttpRequest) -> JsonResponse:
    _, _, denied = check_plant_roles(
        request, ("OPERATION_HEAD", "PLANT_HEAD"), "create user account", require_actor=True
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        res = create_user_account(
            username=str(body.get("username") or ""),
            full_name=str(body.get("full_name") or ""),
            role=str(body.get("role") or ""),
            password=str(body.get("password") or ""),
            assigned_mf=str(body.get("assigned_mf") or "ALL"),
            assigned_shift=str(body.get("assigned_shift") or "ALL"),
        )
        if not res.get("ok"):
            return JsonResponse(res, status=400)
        return JsonResponse({**res, "users": list_all_users()})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc) or "Failed to create user"}, status=500)


@mis_csrf_policy
@require_POST
def api_users_update(request: HttpRequest) -> JsonResponse:
    actor_user, _, denied = check_plant_roles(
        request, ("OPERATION_HEAD", "PLANT_HEAD"), "update user account", require_actor=True
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        res = update_user_account(
            user_id_raw=str(body.get("user_id") or ""),
            actor_user_id=actor_user.pk if actor_user else 0,
            new_password=(
                str(body.get("new_password")) if body.get("new_password") is not None else None
            ),
            is_active=body.get("is_active") if isinstance(body.get("is_active"), bool) else None,
            full_name=str(body.get("full_name")) if body.get("full_name") is not None else None,
            assigned_mf=str(body.get("assigned_mf")) if body.get("assigned_mf") is not None else None,
            assigned_shift=(
                str(body.get("assigned_shift")) if body.get("assigned_shift") is not None else None
            ),
        )
        if not res.get("ok"):
            return JsonResponse(res, status=400)
        return JsonResponse({**res, "users": list_all_users()})
    except Exception as exc:
        return JsonResponse({"ok": False, "error": str(exc) or "Failed to update user"}, status=500)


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
    actor_user, _ = get_request_actor(request)
    try:
        body = _parse_json_body(request)
        raw_period = str(body.get("period") or "").strip()
        if not is_valid_period_ym(raw_period):
            return JsonResponse(
                {"ok": False, "error": "Invalid period format. Expected YYYY-MM."},
                status=400,
            )
        rec = register_period(raw_period, user=actor_user)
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
        _, safe_user = get_request_actor(request)
        period_ym = normalize_period_ym(request.GET.get("period"))
        full_payload = get_live_dashboard_payload(period_ym=period_ym)
        scoped_payload = build_scoped_data_for_user(full_payload, safe_user)
        return JsonResponse(scoped_payload)
    except Exception as exc:
        return JsonResponse(
            {"error": str(exc) or "Failed to build strict data payload"},
            status=500,
        )


# 2. 4M Deviation & Escalation Register CRUD (Per-Month PostgreSQL + MinIO Excel mirror)
@mis_csrf_policy
@require_POST
def api_save_4m(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "TEAM_LEADER",
            "SHIFT_SUPERVISOR",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "add or edit 4M deviations",
        fallback_codenames=("manage_4m_deviations",),
    )
    if denied:
        return denied
    try:
        body = dict(_parse_json_body(request))
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        if safe_user:
            role = safe_user.get("role", "")
            target_mf = str(body.get("Mini Factory") or "").strip()
            if role in ("TEAM_LEADER", "PRODUCTION_COORDINATOR", "MF_MANAGER"):
                if not mf_matches(safe_user["assigned_mf"], target_mf):
                    return JsonResponse(
                        {
                            "ok": False,
                            "error": f"You can only log/edit 4M issues for {safe_user['assigned_mf']}.",
                        },
                        status=403,
                    )
                body["Mini Factory"] = safe_user["assigned_mf"]
            if role in ("TEAM_LEADER", "SHIFT_SUPERVISOR"):
                body["Shift"] = safe_user["assigned_shift"]

        result = save_4m_deviation(
            body, period_ym=period_ym, user=actor_user, actor=safe_user
        )
        if not result.get("ok"):
            return JsonResponse(result, status=400)
        scoped = build_scoped_data_for_user(
            get_live_dashboard_payload(period_ym=period_ym), safe_user
        )
        return JsonResponse({**result, "deviations": scoped["deviations"], "payload": scoped})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error saving 4M entry"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_delete_4m(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        ("PRODUCTION_COORDINATOR", "MF_MANAGER", "PLANT_HEAD", "OPERATION_HEAD"),
        "delete 4M deviations",
        fallback_codenames=("manage_4m_deviations",),
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        entry_id = str(body.get("Entry_ID") or "").strip()
        if safe_user and safe_user.get("role") in ("PRODUCTION_COORDINATOR", "MF_MANAGER"):
            found = next(
                (d for d in get_deviations_list(period_ym) if d.get("Entry_ID") == entry_id),
                None,
            )
            if found and not mf_matches(safe_user["assigned_mf"], found.get("Mini Factory")):
                return JsonResponse(
                    {
                        "ok": False,
                        "error": f"You can only delete 4M entries for {safe_user['assigned_mf']}.",
                    },
                    status=403,
                )
        result = delete_4m_deviation(entry_id, period_ym=period_ym, user=actor_user)
        scoped = build_scoped_data_for_user(
            get_live_dashboard_payload(period_ym=period_ym), safe_user
        )
        return JsonResponse({**result, "deviations": scoped["deviations"], "payload": scoped})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Error deleting 4M entry"},
            status=500,
        )


# 2B. 6-Stage Escalation & Approval Workflow Action APIs
@mis_csrf_policy
@require_POST
def api_workflow_action(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "SHIFT_SUPERVISOR",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "perform workflow action",
        require_actor=True,
    )
    if denied or safe_user is None:
        return denied or JsonResponse(
            {"ok": False, "error": "Authentication required."}, status=401
        )
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        item_type = str(body.get("item_type") or "").strip().upper()
        if item_type not in {"SHIFT_ACTUAL", "DEVIATION_4M"}:
            return JsonResponse(
                {"ok": False, "error": "item_type must be SHIFT_ACTUAL or DEVIATION_4M."},
                status=400,
            )
        mf_4m_update = (
            body.get("mf_4m_update")
            if isinstance(body.get("mf_4m_update"), dict)
            else None
        )
        res = apply_workflow_transition(
            item_type=item_type,
            item_key=str(body.get("item_key") or ""),
            action=str(body.get("action") or ""),
            remark=str(body.get("remark") or ""),
            actor=safe_user,
            period_ym=period_ym,
            mf_4m_update=mf_4m_update,
            user=actor_user,
        )
        if not res.get("ok"):
            return JsonResponse(res, status=400)

        assigned_mf = safe_user["assigned_mf"]
        assigned_shift = safe_user["assigned_shift"]
        scoped_actuals = [
            a
            for a in get_shift_actuals_list(period_ym)
            if mf_matches(assigned_mf, a.get("mf")) and shift_matches(assigned_shift, a.get("shift"))
        ]
        scoped_devs = [
            d
            for d in get_deviations_list(period_ym)
            if mf_matches(assigned_mf, d.get("Mini Factory"))
            and (
                not d.get("Shift")
                or d.get("Shift") == "ALL"
                or shift_matches(assigned_shift, d.get("Shift"))
            )
        ]
        scoped_audit = [
            l
            for l in get_workflow_audit_log_list(period_ym)
            if mf_matches(assigned_mf, l.get("mf"))
            and (
                not l.get("shift")
                or l.get("shift") == "ALL"
                or shift_matches(assigned_shift, l.get("shift"))
            )
        ]
        return JsonResponse(
            {
                **res,
                "team_leader_actuals": scoped_actuals,
                "deviations": scoped_devs,
                "workflow_audit_log": scoped_audit,
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to apply workflow action"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_workflow_bulk_action(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "SHIFT_SUPERVISOR",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "perform bulk workflow action",
        require_actor=True,
    )
    if denied or safe_user is None:
        return denied or JsonResponse(
            {"ok": False, "error": "Authentication required."}, status=401
        )
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        raw_items = body.get("items") if isinstance(body.get("items"), list) else []
        action = str(body.get("action") or "").strip().upper()
        remark = str(body.get("remark") or "")
        if not raw_items or len(raw_items) > 500:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "Select between 1 and 500 items for bulk verification.",
                },
                status=400,
            )
        items: List[Dict[str, str]] = []
        for it in raw_items:
            if not isinstance(it, dict):
                continue
            t = str(it.get("item_type") or "").strip().upper()
            k = str(it.get("item_key") or "").strip()
            if t in {"SHIFT_ACTUAL", "DEVIATION_4M"} and k:
                items.append({"item_type": t, "item_key": k})
        if not items:
            return JsonResponse({"ok": False, "error": "No valid workflow items provided."}, status=400)

        res = apply_bulk_workflow_transitions(
            items=items,
            action=action,
            remark=remark,
            actor=safe_user,
            period_ym=period_ym,
            user=actor_user,
        )
        if not res.get("ok"):
            return JsonResponse(res, status=400)

        assigned_mf = safe_user["assigned_mf"]
        assigned_shift = safe_user["assigned_shift"]
        scoped_actuals = [
            a
            for a in get_shift_actuals_list(period_ym)
            if mf_matches(assigned_mf, a.get("mf")) and shift_matches(assigned_shift, a.get("shift"))
        ]
        scoped_devs = [
            d
            for d in get_deviations_list(period_ym)
            if mf_matches(assigned_mf, d.get("Mini Factory"))
            and (
                not d.get("Shift")
                or d.get("Shift") == "ALL"
                or shift_matches(assigned_shift, d.get("Shift"))
            )
        ]
        scoped_audit = [
            l
            for l in get_workflow_audit_log_list(period_ym)
            if mf_matches(assigned_mf, l.get("mf"))
            and (
                not l.get("shift")
                or l.get("shift") == "ALL"
                or shift_matches(assigned_shift, l.get("shift"))
            )
        ]
        return JsonResponse(
            {
                **res,
                "team_leader_actuals": scoped_actuals,
                "deviations": scoped_devs,
                "workflow_audit_log": scoped_audit,
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to apply bulk workflow action"},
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
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "PRODUCTION_PLANNER",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "rebuild CRM rollover plan",
        fallback_codenames=("run_crm_rollover", "upload_crm", "upload_mb51", "upload_all_mis_files"),
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        ref_date = str(
            body.get("ref_date") or getattr(settings, "MIS_DEFAULT_REF_DATE", "")
        ).strip() or None
        full_payload, rollover_res = recompute_dashboard_snapshot(
            period_ym=period_ym,
            ref_date_iso=ref_date,
            user=actor_user,
            update_crm_db=True,
        )
        scoped_payload = build_scoped_data_for_user(full_payload, safe_user)
        return JsonResponse(
            {
                "ok": True,
                "stored_in_db": True,
                "rollover": rollover_res,
                "payload": scoped_payload,
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to store CRM rollover in database"},
            status=500,
        )


# 5B. Production Planner APIs (Production Planner / Coordinator / MF Mgr / Plant / Op Head)
@mis_csrf_policy
@require_POST
def api_planner_save(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "PRODUCTION_PLANNER",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "update production plan entries",
        fallback_codenames=("upload_prod_plan", "upload_all_mis_files"),
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        rows = body.get("rows") if isinstance(body.get("rows"), list) else []
        if not rows or len(rows) > 2000:
            return JsonResponse(
                {"ok": False, "error": "Provide between 1 and 2000 valid plan rows."},
                status=400,
            )
        if safe_user and safe_user.get("role") in ("PRODUCTION_COORDINATOR", "MF_MANAGER"):
            unauthorized = next(
                (r for r in rows if not mf_matches(safe_user["assigned_mf"], str(r.get("mf") or ""))),
                None,
            )
            if unauthorized:
                return JsonResponse(
                    {
                        "ok": False,
                        "error": f"You can only update production plan rows for {safe_user['assigned_mf']}.",
                    },
                    status=403,
                )
        res = save_daily_plan_entries(rows, period_ym=period_ym, source="MANUAL", user=actor_user)
        scoped = build_scoped_data_for_user(res["payload"], safe_user)
        return JsonResponse({"ok": True, "saved_count": res["saved_count"], "payload": scoped})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to save production plan entries"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_planner_delete(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "PRODUCTION_PLANNER",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "delete production plan entry",
        fallback_codenames=("upload_prod_plan", "upload_all_mis_files"),
    )
    if denied:
        return denied
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        date_val = str(body.get("date") or "").strip()
        mf_val = str(body.get("mf") or "").strip()
        part_val = str(body.get("part") or "").strip()
        if len(date_val) != 10 or not mf_val or not part_val:
            return JsonResponse(
                {"ok": False, "error": "Valid date (YYYY-MM-DD), mf, and part are required."},
                status=400,
            )
        if safe_user and safe_user.get("role") in ("PRODUCTION_COORDINATOR", "MF_MANAGER"):
            if not mf_matches(safe_user["assigned_mf"], mf_val):
                return JsonResponse(
                    {
                        "ok": False,
                        "error": f"You can only delete plan rows for {safe_user['assigned_mf']}.",
                    },
                    status=403,
                )
        res = delete_daily_plan_entry(date_val, mf_val, part_val, period_ym=period_ym, user=actor_user)
        scoped = build_scoped_data_for_user(res["payload"], safe_user)
        return JsonResponse({"ok": True, "payload": scoped})
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to delete production plan row"},
            status=500,
        )


@mis_csrf_policy
@require_POST
def api_planner_upload(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user, denied = check_plant_roles(
        request,
        (
            "PRODUCTION_PLANNER",
            "PRODUCTION_COORDINATOR",
            "MF_MANAGER",
            "PLANT_HEAD",
            "OPERATION_HEAD",
        ),
        "upload production plan workbook",
        fallback_codenames=("upload_prod_plan", "upload_all_mis_files"),
    )
    if denied:
        return denied
    try:
        period_ym = normalize_period_ym(request.POST.get("period") or request.GET.get("period"))
        upload_file = request.FILES.get("file") or (
            request.FILES.getlist("files")[0] if request.FILES.getlist("files") else None
        )
        if not upload_file:
            return JsonResponse(
                {"ok": False, "error": "Please select a valid Production Plan Excel file (.xlsx)."},
                status=400,
            )
        ext = os.path.splitext(upload_file.name or "")[1].lower()
        if ext not in {".xlsx", ".xls", ".xlsm"}:
            return JsonResponse(
                {
                    "ok": False,
                    "error": "Only Excel workbooks (.xlsx, .xls, .xlsm) are supported for Production Plan upload.",
                },
                status=400,
            )
        raw_bytes = upload_file.read()
        if not raw_bytes:
            return JsonResponse(
                {"ok": False, "error": "Uploaded Production Plan file is empty."}, status=400
            )
        res = import_uploaded_production_plan_to_db(
            raw_bytes=raw_bytes,
            filename=upload_file.name,
            period_ym=period_ym,
            user=actor_user,
        )
        scoped = build_scoped_data_for_user(res["payload"], safe_user)
        return JsonResponse(
            {
                "ok": True,
                "file_name": upload_file.name,
                "imported_count": res["imported_count"],
                "payload": scoped,
            }
        )
    except ValueError as exc:
        return JsonResponse({"ok": False, "error": str(exc)}, status=400)
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to import uploaded Production Plan workbook"},
            status=500,
        )


# 5C. Team Leader Shift Production Entry API (Strict MF & Shift Ownership)
@mis_csrf_policy
@require_POST
def api_team_leader_save(request: HttpRequest) -> JsonResponse:
    actor_user, safe_user = get_request_actor(request)
    if is_auth_enforced() and safe_user is None:
        return JsonResponse({"ok": False, "error": "Authentication required."}, status=401)
    if safe_user and safe_user.get("role") == "SHIFT_SUPERVISOR":
        return JsonResponse(
            {
                "ok": False,
                "error": "Shift Supervisor has verify-only access and cannot add or edit shift production entries.",
            },
            status=403,
        )
    try:
        body = _parse_json_body(request)
        period_ym = normalize_period_ym(body.get("period") or request.GET.get("period"))
        raw_entries = body.get("entries") if isinstance(body.get("entries"), list) else []
        if not raw_entries or len(raw_entries) > 2000:
            return JsonResponse(
                {"ok": False, "error": "Provide between 1 and 2000 shift production entries."},
                status=400,
            )

        entries: List[Dict[str, Any]] = []
        for raw_e in raw_entries:
            if not isinstance(raw_e, dict):
                continue
            e = dict(raw_e)
            if safe_user:
                role = safe_user.get("role", "")
                if role == "TEAM_LEADER":
                    if not mf_matches(safe_user["assigned_mf"], str(e.get("mf") or "")) or not shift_matches(
                        safe_user["assigned_shift"], str(e.get("shift") or "")
                    ):
                        return JsonResponse(
                            {
                                "ok": False,
                                "error": (
                                    f"Team Leader can only submit entries for "
                                    f"{safe_user['assigned_mf']} — Shift {safe_user['assigned_shift']}."
                                ),
                            },
                            status=403,
                        )
                    e["mf"] = safe_user["assigned_mf"]
                    e["shift"] = safe_user["assigned_shift"]
                    e["team_leader"] = safe_user["full_name"]
                elif role in ("PRODUCTION_COORDINATOR", "MF_MANAGER"):
                    if not mf_matches(safe_user["assigned_mf"], str(e.get("mf") or "")):
                        return JsonResponse(
                            {
                                "ok": False,
                                "error": f"You can only update entries for {safe_user['assigned_mf']}.",
                            },
                            status=403,
                        )
            entries.append(e)

        save_res = save_shift_actuals(
            entries, period_ym=period_ym, actor=safe_user, user=actor_user
        )
        if save_res["saved_count"] == 0 and save_res["skipped_past_day"] > 0:
            return JsonResponse(
                {
                    "ok": False,
                    "error": (
                        f"Entries can only be added or edited for today ({save_res['server_today']}). "
                        "Past or future day entries are locked."
                    ),
                    "skipped_past_day": save_res["skipped_past_day"],
                    "server_today": save_res["server_today"],
                },
                status=400,
            )

        scoped = build_scoped_data_for_user(
            get_live_dashboard_payload(period_ym=period_ym), safe_user
        )
        all_actuals = (
            scoped.get("team_leader_actuals")
            if (safe_user and safe_user.get("role") == "TEAM_LEADER")
            else get_shift_actuals_list(period_ym)
        )
        return JsonResponse(
            {
                "ok": True,
                "saved_count": save_res["saved_count"],
                "skipped_locked": save_res["skipped_locked"],
                "skipped_past_day": save_res["skipped_past_day"],
                "server_today": save_res["server_today"],
                "team_leader_actuals": all_actuals,
                "payload": scoped,
            }
        )
    except Exception as exc:
        return JsonResponse(
            {"ok": False, "error": str(exc) or "Failed to save Team Leader shift production entries"},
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

        actor_user, safe_user = get_request_actor(request)
        _created_recs, matched_saved, skipped_files, payload = ingest_uploaded_excel_files(
            files_with_bytes=files_with_bytes,
            period_ym=period_ym,
            rel_paths=rel_paths,
            raw_subfolder=raw_subfolder,
            user=actor_user,
            recompute=True,
        )
        scoped_payload = build_scoped_data_for_user(payload, safe_user) if payload else payload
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
                "payload": scoped_payload,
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
    actor_user, safe_user = get_request_actor(request)
    summary = get_user_permissions_summary(actor_user or request.user)
    summary["plant_user"] = safe_user
    return JsonResponse(summary)
