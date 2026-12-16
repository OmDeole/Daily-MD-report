"""
Creates ready-to-use Django `auth.Group` roles mapped to granular multi-file
upload permissions on `InputFileUpload`.

Admins in the monolith can assign 1 or multiple Groups to any employee (or check
specific `Can upload <file>` permissions directly on a Group or User in Django Admin).
"""
from __future__ import annotations

from typing import Dict, List
from django.contrib.auth.models import Group, Permission
from django.contrib.contenttypes.models import ContentType
from django.core.management.base import BaseCommand

from executive_mis.constants import ALL_INPUT_MODEL_PERMISSIONS
from executive_mis.models import InputFileUpload

DEFAULT_ROLE_GROUPS: Dict[str, List[str]] = {
    "MIS_Admin": [code for code, _ in ALL_INPUT_MODEL_PERMISSIONS],
    "MIS_Executive_Viewer": [
        "view_mis_dashboard",
        "manage_callouts",
    ],
    "MIS_PPC_Planner": [
        "view_mis_dashboard",
        "upload_crm",
        "upload_prod_plan",
        "upload_demand",
        "upload_calendar",
        "run_crm_rollover",
        "manage_4m_deviations",
    ],
    "MIS_SAP_Inventory_Uploader": [
        "view_mis_dashboard",
        "upload_mb51",
        "upload_mb52",
        "upload_master",
        "run_crm_rollover",
    ],
    "MIS_SCM_RMPM_Uploader": [
        "view_mis_dashboard",
        "upload_rmpm",
        "upload_mb51",
        "upload_mb52",
        "manage_4m_deviations",
    ],
    "MIS_Finance_Uploader": [
        "view_mis_dashboard",
        "upload_price",
        "upload_exchange",
    ],
    "MIS_HR_Manpower_Admin": [
        "view_mis_dashboard",
        "upload_manpower_req",
        "upload_manpower_mf1",
        "upload_manpower_mf2",
        "upload_manpower_mf3",
        "upload_manpower_machining",
        "manage_manpower_actions",
    ],
    "MIS_MF1_Supervisor": [
        "view_mis_dashboard",
        "upload_manpower_mf1",
        "manage_manpower_actions",
        "manage_4m_deviations",
    ],
    "MIS_MF2_Supervisor": [
        "view_mis_dashboard",
        "upload_manpower_mf2",
        "manage_manpower_actions",
        "manage_4m_deviations",
    ],
    "MIS_MF3_Supervisor": [
        "view_mis_dashboard",
        "upload_manpower_mf3",
        "manage_manpower_actions",
        "manage_4m_deviations",
    ],
    "MIS_Machining_Supervisor": [
        "view_mis_dashboard",
        "upload_manpower_machining",
        "manage_manpower_actions",
        "manage_4m_deviations",
    ],
    # 7 Plant Workflow Role Groups (upstream 48d83ce)
    "MIS_Operation_Head": [code for code, _ in ALL_INPUT_MODEL_PERMISSIONS],
    "MIS_Plant_Head": [code for code, _ in ALL_INPUT_MODEL_PERMISSIONS],
    "MIS_Production_Planner": [
        "view_mis_dashboard",
        "upload_crm",
        "upload_prod_plan",
        "upload_demand",
        "upload_calendar",
        "manage_mis_periods",
        "run_crm_rollover",
    ],
    "MIS_Production_Coordinator": [
        "view_mis_dashboard",
        "upload_prod_plan",
        "manage_mis_periods",
        "manage_4m_deviations",
        "run_crm_rollover",
    ],
    "MIS_MF_Manager": [
        "view_mis_dashboard",
        "upload_prod_plan",
        "manage_mis_periods",
        "manage_4m_deviations",
        "manage_callouts",
        "manage_manpower_actions",
        "run_crm_rollover",
    ],
    "MIS_Shift_Supervisor": [
        "view_mis_dashboard",
        "manage_4m_deviations",
    ],
    "MIS_Team_Leader": [
        "view_mis_dashboard",
        "manage_4m_deviations",
    ],
}


class Command(BaseCommand):
    help = (
        "Create or update namespaced Django Groups with granular MIS Excel upload permissions "
        "without disturbing any other monolith roles or non-MIS permissions."
    )

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--prefix",
            type=str,
            default="MIS_",
            help="Group name prefix so MIS roles stay cleanly isolated from other monolith groups.",
        )

    def handle(self, *args, **options) -> None:
        prefix = str(options.get("prefix") or "MIS_")
        ct = ContentType.objects.get_for_model(InputFileUpload)
        perms_by_code: Dict[str, Permission] = {}
        for codename, label in ALL_INPUT_MODEL_PERMISSIONS:
            perm, _ = Permission.objects.update_or_create(
                content_type=ct,
                codename=codename,
                defaults={"name": label},
            )
            perms_by_code[codename] = perm

        all_mis_perm_ids = [p.id for p in perms_by_code.values()]

        for default_name, codenames in DEFAULT_ROLE_GROUPS.items():
            suffix = default_name[4:] if default_name.startswith("MIS_") else default_name
            group_name = f"{prefix}{suffix}"
            grp, created = Group.objects.get_or_create(name=group_name)
            # Only update MIS permissions on the group; never remove non-MIS monolith permissions
            grp.permissions.remove(*all_mis_perm_ids)
            grp.permissions.add(*[perms_by_code[c] for c in codenames if c in perms_by_code])
            verb = "Created" if created else "Updated"
            self.stdout.write(
                self.style.SUCCESS(f"{verb} group '{group_name}' ({len(codenames)} MIS permissions)")
            )
