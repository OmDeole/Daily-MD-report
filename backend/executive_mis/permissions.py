"""
Role-Based Access Control (RBAC) helpers combining:
1. Django's `auth.Group` + per-file `auth.Permission` (`upload_crm`, `upload_mb51`, etc.).
2. The 7 Plant Workflow Roles (`MisUserScope`) with Mini-Factory & Shift scoping.
3. Seamless dual auth resolution (Bearer token OR Django monolith session cookie).
"""
from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple
from django.conf import settings
from django.http import HttpRequest, JsonResponse

from .auth_service import resolve_request_auth
from .constants import ACTION_PERMISSIONS, APP_LABEL, FILE_SLOTS, FileSlotSpec


def is_auth_enforced() -> bool:
    return bool(getattr(settings, "MIS_ENFORCE_AUTH", False))


def get_request_actor(request: HttpRequest) -> Tuple[Optional[Any], Optional[Dict[str, Any]]]:
    """
    Returns `(django_user, safe_user_dict)`.
    If `MIS_ENFORCE_AUTH=False` and no user signed in via `/api/auth/login`,
    returns `(None, None)`.
    """
    user, safe, _tok = resolve_request_auth(request)
    return user, safe


def check_read_access(request: HttpRequest) -> Optional[JsonResponse]:
    user, _safe, _tok = resolve_request_auth(request)
    if user is not None:
        return None
    if not is_auth_enforced() or bool(getattr(settings, "MIS_ALLOW_ANONYMOUS_READ", True)):
        return None
    return JsonResponse(
        {"ok": False, "error": "Authentication required. Please sign in."},
        status=401,
    )


def check_plant_roles(
    request: HttpRequest,
    allowed_roles: Sequence[str],
    action_label: str = "perform this action",
    require_actor: bool = False,
    fallback_codenames: Tuple[str, ...] = (),
) -> Tuple[Optional[Any], Optional[Dict[str, Any]], Optional[JsonResponse]]:
    """
    Resolve current authenticated actor and verify their Plant Role is in `allowed_roles`
    (or possesses a fallback Django permission codename).
    When `MIS_ENFORCE_AUTH=False` and no user signed in (`require_actor=False`), allows as
    default Operation Head (while enforcing role rules whenever a user is signed in).
    """
    user, safe, _tok = resolve_request_auth(request)
    if user is None:
        if not is_auth_enforced() and not require_actor:
            default_actor = {
                "user_id": "USR_OPEN",
                "username": "system",
                "full_name": "Operation Head",
                "role": "OPERATION_HEAD",
                "role_label": "Operation Head",
                "assigned_mf": "ALL",
                "assigned_shift": "ALL",
                "is_active": 1,
            }
            return None, default_actor, None
        if not is_auth_enforced() and require_actor:
            default_actor = {
                "user_id": "USR_OPEN",
                "username": "system",
                "full_name": "Operation Head",
                "role": "OPERATION_HEAD",
                "role_label": "Operation Head",
                "assigned_mf": "ALL",
                "assigned_shift": "ALL",
                "is_active": 1,
            }
            return None, default_actor, None
        return (
            None,
            None,
            JsonResponse(
                {"ok": False, "error": f"Authentication required to {action_label}."},
                status=401,
            ),
        )

    if getattr(user, "is_superuser", False):
        return user, safe, None

    if allowed_roles and safe and safe.get("role") not in allowed_roles:
        for fb in fallback_codenames:
            if user.has_perm(f"{APP_LABEL}.{fb}"):
                return user, safe, None
        return (
            user,
            safe,
            JsonResponse(
                {
                    "ok": False,
                    "error": f"Permission denied: role '{safe.get('role_label', safe.get('role'))}' cannot {action_label}.",
                },
                status=403,
            ),
        )
    return user, safe, None


def can_user_upload_slot(user, slot_spec: FileSlotSpec) -> bool:
    if not is_auth_enforced():
        return True
    if not user or not getattr(user, "is_authenticated", False):
        return False
    if getattr(user, "is_superuser", False):
        return True
    if user.has_perm(f"{APP_LABEL}.upload_all_mis_files"):
        return True
    return user.has_perm(f"{APP_LABEL}.{slot_spec.perm_codename}")


def check_upload_slots_access(
    request: HttpRequest, resolved_slots: List[Tuple[str, FileSlotSpec]]
) -> Optional[JsonResponse]:
    user, safe, _tok = resolve_request_auth(request)
    if not is_auth_enforced():
        return None
    if not user:
        return JsonResponse(
            {"ok": False, "error": "Authentication required to upload files."},
            status=401,
        )

    # Plant roles allowed to upload general Input folder files if they have file perms OR role
    if safe and safe.get("role") in ("TEAM_LEADER", "SHIFT_SUPERVISOR") and not getattr(
        user, "is_superuser", False
    ):
        return JsonResponse(
            {
                "ok": False,
                "error": f"Role '{safe.get('role_label')}' cannot upload Input folder workbooks.",
            },
            status=403,
        )

    denied: List[str] = []
    for fname, spec in resolved_slots:
        if not can_user_upload_slot(user, spec):
            denied.append(f"{fname} (requires permission '{APP_LABEL}.{spec.perm_codename}')")

    if denied:
        return JsonResponse(
            {
                "ok": False,
                "error": f"Permission denied for file upload: {'; '.join(denied)}",
                "denied_files": denied,
            },
            status=403,
        )
    return None


def check_action_permission(
    request: HttpRequest,
    perm_codename: str,
    action_label: str,
    fallback_codenames: Tuple[str, ...] = (),
) -> Optional[JsonResponse]:
    if not is_auth_enforced():
        return None

    user, _safe, _tok = resolve_request_auth(request)
    if not user:
        return JsonResponse(
            {"ok": False, "error": f"Authentication required to {action_label}."},
            status=401,
        )
    if getattr(user, "is_superuser", False):
        return None
    if user.has_perm(f"{APP_LABEL}.{perm_codename}"):
        return None
    for fb in fallback_codenames:
        if user.has_perm(f"{APP_LABEL}.{fb}"):
            return None

    return JsonResponse(
        {
            "ok": False,
            "error": f"Permission denied: your role cannot {action_label} ('{APP_LABEL}.{perm_codename}').",
        },
        status=403,
    )


def check_period_create_access(request: HttpRequest) -> Optional[JsonResponse]:
    if not is_auth_enforced():
        return None
    user, safe, _tok = resolve_request_auth(request)
    if not user:
        return JsonResponse(
            {"ok": False, "error": "Authentication required to create a monthly period."},
            status=401,
        )
    if getattr(user, "is_superuser", False) or user.has_perm(
        f"{APP_LABEL}.manage_mis_periods"
    ):
        return None
    if safe and safe.get("role") in (
        "PRODUCTION_PLANNER",
        "PRODUCTION_COORDINATOR",
        "MF_MANAGER",
        "PLANT_HEAD",
        "OPERATION_HEAD",
    ):
        return None
    if any(can_user_upload_slot(user, s) for s in FILE_SLOTS):
        return None
    return JsonResponse(
        {
            "ok": False,
            "error": "Permission denied: your role cannot create new monthly reporting periods.",
        },
        status=403,
    )


def get_user_permissions_summary(user) -> Dict[str, object]:
    is_auth = bool(user and getattr(user, "is_authenticated", False))
    allowed_slots = [s.slot for s in FILE_SLOTS if can_user_upload_slot(user, s)]
    allowed_actions = []
    for code, _lbl in ACTION_PERMISSIONS:
        if not is_auth_enforced() or (
            is_auth and (getattr(user, "is_superuser", False) or user.has_perm(f"{APP_LABEL}.{code}"))
        ):
            allowed_actions.append(code)

    groups = list(user.groups.values_list("name", flat=True)) if is_auth else []
    return {
        "authenticated": is_auth,
        "username": user.get_username() if is_auth else None,
        "is_superuser": bool(getattr(user, "is_superuser", False)) if is_auth else False,
        "auth_enforced": is_auth_enforced(),
        "groups": groups,
        "allowed_upload_slots": allowed_slots,
        "allowed_actions": allowed_actions,
    }
