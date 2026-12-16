"""
Django-native authentication, session + Bearer token management, first-run
bootstrap, and user directory management for the 7 Plant Workflow Roles.

Integrates cleanly with an existing Django monolith:
- Uses Django's `AUTH_USER_MODEL` (`User`), password hashers, `authenticate()`,
  and `login()` / `logout()` session cookies.
- Also issues `MisAuthToken` Bearer tokens so the SPA's `Authorization: Bearer`
  header AND monolith Django session cookies both work seamlessly.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import os
import re
import secrets
from typing import Any, Dict, List, Optional, Tuple

from django.conf import settings
from django.contrib.auth import authenticate, get_user_model, login, logout
from django.contrib.auth.models import Group
from django.db import transaction
from django.http import HttpRequest
from django.utils import timezone

from .constants import (
    PLANT_ROLES,
    ROLE_LABELS,
    normalize_mf_scope,
    normalize_shift_scope,
    role_requires_login_shift,
)
from .models import MisAuthToken, MisUserScope

User = get_user_model()

USERNAME_RE = re.compile(r"^[a-z0-9._-]{3,32}$")
TOKEN_TTL_HOURS = 12

ROLE_GROUP_NAMES: Dict[str, str] = {
    "OPERATION_HEAD": "MIS_Operation_Head",
    "PLANT_HEAD": "MIS_Plant_Head",
    "PRODUCTION_PLANNER": "MIS_Production_Planner",
    "PRODUCTION_COORDINATOR": "MIS_Production_Coordinator",
    "MF_MANAGER": "MIS_MF_Manager",
    "SHIFT_SUPERVISOR": "MIS_Shift_Supervisor",
    "TEAM_LEADER": "MIS_Team_Leader",
}

GROUP_NAME_TO_ROLE: Dict[str, str] = {v: k for k, v in ROLE_GROUP_NAMES.items()}

ROLE_ORDER: Dict[str, int] = {
    "OPERATION_HEAD": 1,
    "PLANT_HEAD": 2,
    "PRODUCTION_PLANNER": 3,
    "MF_MANAGER": 4,
    "PRODUCTION_COORDINATOR": 5,
    "SHIFT_SUPERVISOR": 6,
    "TEAM_LEADER": 7,
}


def _sha256_hex(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def is_password_required_mode() -> bool:
    """
    When `MIS_ENFORCE_AUTH=True` (or `MIS_PASSWORD_REQUIRED_AUTH=True`),
    users must authenticate with passwords.
    When `MIS_ENFORCE_AUTH=False` (standalone open/demo mode), password-free
    role dropdown sign-in is enabled via `login_users`.
    """
    if bool(getattr(settings, "MIS_ENFORCE_AUTH", False)):
        return True
    if bool(getattr(settings, "MIS_PASSWORD_REQUIRED_AUTH", False)):
        return True
    if os.environ.get("ADMIN_PASSCODE", "").strip():
        return True
    return False


def get_or_infer_user_scope(user) -> MisUserScope:
    """
    Return the user's `MisUserScope`, or infer a safe role from their
    monolith `is_superuser` flag or `MIS_*` Django Group membership.
    Never elevates an unmapped monolith user to `PLANT_HEAD` / `OPERATION_HEAD`.
    """
    scope = getattr(user, "mis_scope", None)
    if scope is None:
        scope = MisUserScope.objects.filter(user=user).first()
    if scope is not None:
        return scope

    inferred_role = "EXECUTIVE_VIEWER"
    inferred_mf = "ALL"

    if getattr(user, "is_superuser", False):
        inferred_role = "OPERATION_HEAD"
    else:
        user_groups = set(user.groups.values_list("name", flat=True))
        if "MIS_Admin" in user_groups:
            inferred_role = "OPERATION_HEAD"
        else:
            for g_name in user_groups:
                if g_name in GROUP_NAME_TO_ROLE:
                    inferred_role = GROUP_NAME_TO_ROLE[g_name]
                    break
            else:
                legacy_map = {
                    "MIS_PPC_Planner": ("PRODUCTION_PLANNER", "ALL"),
                    "MIS_MF1_Supervisor": ("PRODUCTION_COORDINATOR", "MF1"),
                    "MIS_MF2_Supervisor": ("PRODUCTION_COORDINATOR", "MF2"),
                    "MIS_MF3_Supervisor": ("PRODUCTION_COORDINATOR", "MF3"),
                    "MIS_Machining_Supervisor": ("PRODUCTION_COORDINATOR", "Machining"),
                }
                for g_name, (r_val, mf_val) in legacy_map.items():
                    if g_name in user_groups:
                        inferred_role = r_val
                        inferred_mf = mf_val
                        break

    scope, _ = MisUserScope.objects.get_or_create(
        user=user,
        defaults={
            "full_name": user.get_full_name().strip() or user.get_username(),
            "role": inferred_role,
            "assigned_mf": inferred_mf,
            "assigned_shift": "ALL",
        },
    )
    return scope


def user_to_safe_dict(user, session_shift: str = "ALL") -> Dict[str, Any]:
    scope = get_or_infer_user_scope(user)
    return scope.to_safe_user(session_shift=session_shift)


def _sync_user_role_group(user, role: str) -> None:
    """Attach the matching `MIS_<Role>` Django Group without touching non-MIS groups."""
    mis_role_group_names = list(ROLE_GROUP_NAMES.values())
    mis_groups = Group.objects.filter(name__in=mis_role_group_names)
    user.groups.remove(*mis_groups)
    target_name = ROLE_GROUP_NAMES.get(role)
    if target_name:
        grp = Group.objects.filter(name=target_name).first()
        if grp:
            user.groups.add(grp)


def validate_role_scope(
    role: str, assigned_mf: str, _assigned_shift: str = "ALL"
) -> Tuple[str, str, Optional[str]]:
    mf = normalize_mf_scope(assigned_mf)
    if role == "TEAM_LEADER":
        if mf == "ALL":
            return (
                mf,
                "ALL",
                "Team Leader must be assigned to a specific Mini Factory (MF1, MF2, MF3, or Machining).",
            )
        return mf, "ALL", None
    if role == "SHIFT_SUPERVISOR":
        return "ALL", "ALL", None
    if role in ("PRODUCTION_COORDINATOR", "MF_MANAGER"):
        if mf == "ALL":
            return (
                mf,
                "ALL",
                f"{ROLE_LABELS.get(role, role)} must be assigned to a specific Mini Factory (MF1, MF2, MF3, or Machining).",
            )
        return mf, "ALL", None
    return "ALL", "ALL", None


def ensure_default_role_accounts() -> None:
    """Seed password-free role accounts ONLY when `is_password_required_mode()` is False."""
    if is_password_required_mode():
        return

    mfs = [
        ("mf1", "MF1"),
        ("mf2", "MF2"),
        ("mf3", "MF3"),
        ("mc", "Machining"),
    ]

    with transaction.atomic():
        def add_account(uname: str, fname: str, role: str, mf: str) -> None:
            user_obj = User.objects.filter(username=uname).first()
            if user_obj is None:
                user_obj = User.objects.create_user(
                    username=uname,
                    password=secrets.token_urlsafe(24),
                    is_active=True,
                )
            MisUserScope.objects.get_or_create(
                user=user_obj,
                defaults={
                    "full_name": fname,
                    "role": role,
                    "assigned_mf": mf,
                    "assigned_shift": "ALL",
                },
            )
            _sync_user_role_group(user_obj, role)

        add_account("op_head", "Operation Head", "OPERATION_HEAD", "ALL")
        add_account("plant_head", "Plant Head", "PLANT_HEAD", "ALL")
        add_account("planner", "Production Planner", "PRODUCTION_PLANNER", "ALL")
        for code, name in mfs:
            add_account(f"mfm_{code}", f"{name} Mini Factory Manager", "MF_MANAGER", name)
        for code, name in mfs:
            add_account(f"pc_{code}", f"{name} Production Coordinator", "PRODUCTION_COORDINATOR", name)
        add_account("shift_supervisor", "Plant Shift Supervisor", "SHIFT_SUPERVISOR", "ALL")
        for code, name in mfs:
            add_account(f"tl_{code}", f"{name} Team Leader", "TEAM_LEADER", name)


def list_login_dropdown_users() -> List[Dict[str, Any]]:
    scopes = (
        MisUserScope.objects.select_related("user")
        .filter(user__is_active=True)
    )
    items = []
    for sc in scopes:
        items.append(
            {
                "username": sc.user.get_username(),
                "full_name": sc.full_name or sc.user.get_full_name().strip() or sc.user.get_username(),
                "role": sc.role,
                "role_label": ROLE_LABELS.get(sc.role, sc.role),
                "assigned_mf": sc.assigned_mf,
                "assigned_shift": "ALL",
                "requires_shift": role_requires_login_shift(sc.role),
            }
        )
    items.sort(
        key=lambda r: (
            ROLE_ORDER.get(r["role"], 99),
            r["assigned_mf"],
            r["username"],
        )
    )
    return items


def create_token_for_user(user, session_shift: str = "ALL") -> str:
    raw_token = secrets.token_hex(32)
    token_hash = _sha256_hex(raw_token)
    now = timezone.now()
    expires = now + dt.timedelta(hours=TOKEN_TTL_HOURS)
    safe_shift = normalize_shift_scope(session_shift)
    MisAuthToken.objects.filter(expires_at__lt=now).delete()
    MisAuthToken.objects.create(
        token_hash=token_hash,
        user=user,
        session_shift=safe_shift,
        expires_at=expires,
    )
    return raw_token


def extract_bearer_token(request: HttpRequest) -> str:
    auth_hdr = str(request.META.get("HTTP_AUTHORIZATION") or "").strip()
    if auth_hdr.lower().startswith("bearer "):
        return auth_hdr[7:].strip()
    return str(request.GET.get("token") or "").strip()


def resolve_request_auth(request: HttpRequest) -> Tuple[Optional[Any], Optional[Dict[str, Any]], str]:
    """
    Resolve `(django_user, safe_user_dict, raw_token)` from EITHER:
    1. `Authorization: Bearer <token>` (`MisAuthToken`), OR
    2. Django session (`request.user` + `request.session["mis_session_shift"]`).
    """
    raw_token = extract_bearer_token(request)
    if raw_token:
        token_hash = _sha256_hex(raw_token)
        tok = (
            MisAuthToken.objects.select_related("user", "user__mis_scope")
            .filter(token_hash=token_hash, expires_at__gt=timezone.now(), user__is_active=True)
            .first()
        )
        if tok:
            safe = user_to_safe_dict(tok.user, session_shift=tok.session_shift)
            return tok.user, safe, raw_token

    user = getattr(request, "user", None)
    if user and getattr(user, "is_authenticated", False) and getattr(user, "is_active", True):
        sess_shift = "ALL"
        if hasattr(request, "session"):
            sess_shift = str(request.session.get("mis_session_shift", "ALL"))
        safe = user_to_safe_dict(user, session_shift=sess_shift)
        return user, safe, ""

    return None, None, ""


def get_auth_bootstrap_status(request: Optional[HttpRequest] = None) -> Dict[str, Any]:
    pw_required = is_password_required_mode()
    if not pw_required:
        ensure_default_role_accounts()

    active_count = User.objects.filter(is_active=True).count()
    has_users = active_count > 0
    has_env_admin = bool(os.environ.get("ADMIN_PASSCODE", "").strip())

    session_user = None
    if request is not None:
        _, safe, _ = resolve_request_auth(request)
        session_user = safe

    return {
        "initialized": has_users,
        "needs_setup": pw_required and (not has_users) and (not has_env_admin),
        "has_env_admin": has_env_admin,
        "password_required": pw_required,
        "user_count": active_count,
        "login_users": [] if pw_required else list_login_dropdown_users(),
        "session_user": session_user,
    }


@transaction.atomic
def bootstrap_first_run_admin(
    request: HttpRequest,
    username: str,
    full_name: str,
    password: str,
    seed_plant_roles: bool = False,
    directory_password: Optional[str] = None,
) -> Dict[str, Any]:
    if User.objects.exists():
        return {
            "ok": False,
            "error": "System is already initialized. Please sign in with your credentials.",
        }

    uname = str(username or "").strip().lower()
    fname = str(full_name or "").strip() or "Operation Head"
    pw = str(password or "")
    if not USERNAME_RE.match(uname):
        return {
            "ok": False,
            "error": "Username must be 3-32 characters (letters, numbers, dot, underscore, hyphen).",
        }
    if len(pw) < 6:
        return {"ok": False, "error": "Password must be at least 6 characters."}

    dir_pw = str(directory_password if directory_password is not None else pw)
    if seed_plant_roles and len(dir_pw) < 6:
        return {
            "ok": False,
            "error": "Role directory password must be at least 6 characters.",
        }

    admin_user = User.objects.create_superuser(
        username=uname,
        email="",
        password=pw,
        is_active=True,
    )
    MisUserScope.objects.create(
        user=admin_user,
        full_name=fname,
        role="OPERATION_HEAD",
        assigned_mf="ALL",
        assigned_shift="ALL",
    )
    _sync_user_role_group(admin_user, "OPERATION_HEAD")

    seeded_accounts: List[Dict[str, str]] = []
    if seed_plant_roles:
        mfs = [("mf1", "MF1"), ("mf2", "MF2"), ("mf3", "MF3"), ("mc", "Machining")]

        def add_seed(u: str, fn: str, role: str, mf: str) -> None:
            if u == uname or User.objects.filter(username=u).exists():
                return
            usr = User.objects.create_user(username=u, password=dir_pw, is_active=True)
            MisUserScope.objects.create(
                user=usr, full_name=fn, role=role, assigned_mf=mf, assigned_shift="ALL"
            )
            _sync_user_role_group(usr, role)
            seeded_accounts.append(
                {"username": u, "role": ROLE_LABELS.get(role, role), "mf": mf, "shift": "ALL"}
            )

        for code, name in mfs:
            add_seed(f"tl_{code}", f"{name} Team Leader", "TEAM_LEADER", name)
        add_seed("shift_supervisor", "Plant Shift Supervisor", "SHIFT_SUPERVISOR", "ALL")
        add_seed("planner", "Production Planner", "PRODUCTION_PLANNER", "ALL")
        for code, name in mfs:
            add_seed(f"pc_{code}", f"{name} Production Coordinator", "PRODUCTION_COORDINATOR", name)
        for code, name in mfs:
            add_seed(f"mfm_{code}", f"{name} Mini Factory Manager", "MF_MANAGER", name)
        add_seed("plant_head", "Plant Head", "PLANT_HEAD", "ALL")

    login(request, admin_user, backend="django.contrib.auth.backends.ModelBackend")
    if hasattr(request, "session"):
        request.session["mis_session_shift"] = "ALL"

    token = create_token_for_user(admin_user, "ALL")
    return {
        "ok": True,
        "user": user_to_safe_dict(admin_user, "ALL"),
        "token": token,
        "seeded_accounts": seeded_accounts,
    }


def login_with_credentials(
    request: HttpRequest,
    username_raw: str,
    password_raw: str,
    login_shift_raw: Optional[str] = None,
) -> Dict[str, Any]:
    uname = str(username_raw or "").strip().lower()
    pw = str(password_raw or "")
    pw_required = is_password_required_mode()

    if not uname:
        return {"ok": False, "error": "Please select a user."}
    if pw_required and not pw:
        return {"ok": False, "error": "Username and password are required."}

    if not pw_required:
        ensure_default_role_accounts()

    # Optional ADMIN_PASSCODE login override (matches upstream 48d83ce)
    env_pass = os.environ.get("ADMIN_PASSCODE", "").strip()
    if env_pass and uname in ("admin", "ophead") and secrets.compare_digest(pw, env_pass):
        user_obj = User.objects.filter(username=uname).first()
        if user_obj is None:
            user_obj = User.objects.create_superuser(username=uname, email="", password=env_pass)
        MisUserScope.objects.update_or_create(
            user=user_obj,
            defaults={
                "full_name": "Operation Head (Admin)",
                "role": "OPERATION_HEAD",
                "assigned_mf": "ALL",
                "assigned_shift": "ALL",
            },
        )
        _sync_user_role_group(user_obj, "OPERATION_HEAD")
        login(request, user_obj, backend="django.contrib.auth.backends.ModelBackend")
        if hasattr(request, "session"):
            request.session["mis_session_shift"] = "ALL"
        token = create_token_for_user(user_obj, "ALL")
        return {"ok": True, "user": user_to_safe_dict(user_obj, "ALL"), "token": token}

    user_obj = User.objects.filter(username__iexact=uname).first()
    if user_obj is None:
        return {
            "ok": False,
            "error": "Invalid username or password." if pw_required else "Selected user was not found.",
        }
    if not user_obj.is_active:
        return {
            "ok": False,
            "error": "This account has been deactivated. Contact Operation Head or Plant Head.",
        }

    if pw_required:
        auth_user = authenticate(request, username=user_obj.get_username(), password=pw)
        if auth_user is None:
            return {"ok": False, "error": "Invalid username or password."}
        user_obj = auth_user

    scope = get_or_infer_user_scope(user_obj)
    effective_shift = "ALL"
    if role_requires_login_shift(scope.role):
        chosen = normalize_shift_scope(login_shift_raw)
        if chosen not in ("A", "B", "C"):
            return {"ok": False, "error": "Please select your Shift (A, B, or C) to sign in."}
        effective_shift = chosen

    login(request, user_obj, backend="django.contrib.auth.backends.ModelBackend")
    if hasattr(request, "session"):
        request.session["mis_session_shift"] = effective_shift

    token = create_token_for_user(user_obj, effective_shift)
    return {
        "ok": True,
        "user": user_to_safe_dict(user_obj, effective_shift),
        "token": token,
    }


def logout_current_session(request: HttpRequest) -> None:
    raw_token = extract_bearer_token(request)
    if raw_token:
        MisAuthToken.objects.filter(token_hash=_sha256_hex(raw_token)).delete()
    if hasattr(request, "user") and request.user.is_authenticated:
        logout(request)


def list_all_users() -> List[Dict[str, Any]]:
    users = User.objects.select_related("mis_scope").all()
    items = [user_to_safe_dict(u, "ALL") for u in users]
    items.sort(
        key=lambda x: (
            ROLE_ORDER.get(x["role"], 99),
            x["assigned_mf"],
            x["assigned_shift"],
            x["username"],
        )
    )
    return items


@transaction.atomic
def create_user_account(
    username: str,
    full_name: str,
    role: str,
    password: str,
    assigned_mf: str = "ALL",
    assigned_shift: str = "ALL",
) -> Dict[str, Any]:
    uname = str(username or "").strip().lower()
    fname = str(full_name or "").strip()
    role_up = str(role or "").strip().upper()
    pw = str(password or "")

    if not USERNAME_RE.match(uname):
        return {
            "ok": False,
            "error": "Username must be 3-32 lowercase characters (a-z, 0-9, ., _, -).",
        }
    if not fname or len(fname) > 80:
        return {"ok": False, "error": "Full name is required (max 80 characters)."}
    if role_up not in PLANT_ROLES:
        return {"ok": False, "error": "Invalid role selected."}
    if len(pw) < 6:
        return {"ok": False, "error": "Password must be at least 6 characters."}

    mf, shift, err = validate_role_scope(role_up, assigned_mf, assigned_shift)
    if err:
        return {"ok": False, "error": err}

    if User.objects.filter(username__iexact=uname).exists():
        return {"ok": False, "error": f'Username "{uname}" already exists.'}

    user_obj = User.objects.create_user(username=uname, password=pw, is_active=True)
    MisUserScope.objects.create(
        user=user_obj,
        full_name=fname,
        role=role_up,
        assigned_mf=mf,
        assigned_shift=shift,
    )
    _sync_user_role_group(user_obj, role_up)
    return {"ok": True, "user": user_to_safe_dict(user_obj, "ALL")}


@transaction.atomic
def update_user_account(
    user_id_raw: str,
    actor_user_id: str,
    new_password: Optional[str] = None,
    is_active: Optional[bool] = None,
    full_name: Optional[str] = None,
    assigned_mf: Optional[str] = None,
    assigned_shift: Optional[str] = None,
) -> Dict[str, Any]:
    uid_clean = str(user_id_raw or "").strip()
    if uid_clean.upper().startswith("USR_"):
        uid_num_str = uid_clean[4:]
    else:
        uid_num_str = uid_clean

    try:
        target_pk = int(uid_num_str)
    except ValueError:
        return {"ok": False, "error": "User not found."}

    user_obj = User.objects.filter(pk=target_pk).first()
    if not user_obj:
        return {"ok": False, "error": "User not found."}

    if is_active is False and f"USR_{user_obj.pk}" == str(actor_user_id):
        return {"ok": False, "error": "You cannot deactivate your own active account."}

    scope = get_or_infer_user_scope(user_obj)
    next_name = (
        str(full_name).strip()[:80]
        if (full_name is not None and str(full_name).strip())
        else scope.full_name
    )
    mf, shift, err = validate_role_scope(
        scope.role,
        assigned_mf if assigned_mf is not None else scope.assigned_mf,
        assigned_shift if assigned_shift is not None else scope.assigned_shift,
    )
    if err:
        return {"ok": False, "error": err}

    if new_password is not None and new_password != "":
        if len(str(new_password)) < 6:
            return {"ok": False, "error": "New password must be at least 6 characters."}
        user_obj.set_password(str(new_password))
        MisAuthToken.objects.filter(user=user_obj).delete()

    if isinstance(is_active, bool):
        user_obj.is_active = is_active
        if not is_active:
            MisAuthToken.objects.filter(user=user_obj).delete()

    user_obj.save()
    scope.full_name = next_name
    scope.assigned_mf = mf
    scope.assigned_shift = shift
    scope.save()

    return {"ok": True, "user": user_to_safe_dict(user_obj, "ALL")}
