"""
Role-Based Access Control (RBAC) helpers plugged directly into Django's built-in
`auth.Group` and `auth.Permission` system.

How permissions work in the monolith:
- Every Excel file slot has its own Django permission on `InputFileUpload`:
  `executive_mis.upload_crm`, `executive_mis.upload_mb51`, `executive_mis.upload_price`,
  `executive_mis.upload_manpower_mf1`, etc.
- An employee can be assigned 1, 2, or N file upload permissions via one or more
  Django `Group`s (roles) OR directly via `user.user_permissions`.
- Superusers or users with `executive_mis.upload_all_mis_files` can upload any slot.
"""
from __future__ import annotations

from typing import Dict, List, Optional, Tuple
from django.conf import settings
from django.http import HttpRequest, JsonResponse

from .constants import ACTION_PERMISSIONS, APP_LABEL, FILE_SLOTS, FileSlotSpec


def is_auth_enforced() -> bool:
    return bool(getattr(settings, "MIS_ENFORCE_AUTH", False))


def check_read_access(request: HttpRequest) -> Optional[JsonResponse]:
    """Verify the user is allowed to read dashboard data & download input workbooks."""
    if not is_auth_enforced():
        return None
    if bool(getattr(settings, "MIS_ALLOW_ANONYMOUS_READ", False)):
        return None

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Authentication required. Please sign in."},
            status=401,
        )

    if bool(getattr(settings, "MIS_REQUIRE_VIEW_PERM", False)):
        if not (
            user.is_superuser
            or user.has_perm(f"{APP_LABEL}.view_mis_dashboard")
            or user.has_perm(f"{APP_LABEL}.upload_all_mis_files")
        ):
            return JsonResponse(
                {
                    "ok": False,
                    "error": "You do not have permission to view the Executive MIS Dashboard.",
                },
                status=403,
            )
    return None


def can_user_upload_slot(user, slot_spec: FileSlotSpec) -> bool:
    if not is_auth_enforced():
        return True
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    if user.has_perm(f"{APP_LABEL}.upload_all_mis_files"):
        return True
    return user.has_perm(f"{APP_LABEL}.{slot_spec.perm_codename}")


def check_upload_slots_access(
    request: HttpRequest, resolved_slots: List[Tuple[str, FileSlotSpec]]
) -> Optional[JsonResponse]:
    """
    Validate upfront that the logged-in user has permission for EVERY file in the upload batch.
    `resolved_slots` is a list of `(filename, FileSlotSpec)`.
    """
    if not is_auth_enforced():
        return None

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Authentication required to upload files."},
            status=401,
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
    request: HttpRequest, perm_codename: str, action_label: str, fallback_codenames: Tuple[str, ...] = ()
) -> Optional[JsonResponse]:
    """Verify the logged-in user has permission for an interactive write action."""
    if not is_auth_enforced():
        return None

    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": f"Authentication required to {action_label}."},
            status=401,
        )
    if user.is_superuser:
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
    """Allow creating/opening a monthly period if user has `manage_mis_periods` or any upload_* permission."""
    if not is_auth_enforced():
        return None
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return JsonResponse(
            {"ok": False, "error": "Authentication required to create a monthly period."},
            status=401,
        )
    if user.is_superuser or user.has_perm(f"{APP_LABEL}.manage_mis_periods"):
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
    """Return a clean summary of which file slots and actions the current user can perform."""
    is_auth = bool(user and getattr(user, "is_authenticated", False))
    allowed_slots = [s.slot for s in FILE_SLOTS if can_user_upload_slot(user, s)]
    allowed_actions = []
    for code, _lbl in ACTION_PERMISSIONS:
        if not is_auth_enforced() or (
            is_auth and (user.is_superuser or user.has_perm(f"{APP_LABEL}.{code}"))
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
