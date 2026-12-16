"""
Django Admin registration for `executive_mis` with Multi-Month Period filtering,
1-click Rollback to any previous Excel upload version in MinIO, Force Recompute,
and direct download from MinIO.
"""
from __future__ import annotations

import os
from django.contrib import admin, messages
from django.http import HttpRequest, HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .models import (
    CrmRolloverOutput,
    DailyPlanEntry,
    DashboardCallout,
    DashboardSnapshot,
    Deviation4M,
    InputFileUpload,
    ManpowerAction,
    MisUserScope,
    ParsedWorkbookData,
    ReportingPeriod,
    ShiftActualEntry,
    WorkflowAuditLog,
)
from .services import recompute_dashboard_snapshot, rollback_to_upload_version
from .storage import get_mis_storage, guess_excel_content_type


@admin.register(ReportingPeriod)
class ReportingPeriodAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "label",
        "file_count",
        "has_crm_rollover",
        "has_data",
        "created_by",
        "updated_at",
    )
    list_filter = ("year", "has_data", "has_crm_rollover")
    search_fields = ("period_ym", "label")
    actions = ("action_recompute_selected_periods",)

    @admin.action(description="Recompute DashboardSnapshot & CRM Rollover for selected period(s)")
    def action_recompute_selected_periods(self, request: HttpRequest, queryset):
        for p in queryset:
            recompute_dashboard_snapshot(period_ym=p.period_ym, user=request.user)
        self.message_user(
            request,
            f"Recomputed {queryset.count()} period(s) successfully.",
            level=messages.SUCCESS,
        )


@admin.register(InputFileUpload)
class InputFileUploadAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "rel_path",
        "file_slot",
        "is_active",
        "is_generated",
        "file_size_kb",
        "row_count",
        "uploaded_by",
        "uploaded_at",
        "download_link",
    )
    list_filter = ("period_ym", "is_active", "is_generated", "file_slot", "storage_backend")
    search_fields = ("period_ym", "rel_path", "original_filename", "minio_object_key", "sha256")
    readonly_fields = (
        "id",
        "sha256",
        "file_size",
        "sheet_names",
        "row_count",
        "minio_bucket",
        "minio_object_key",
        "storage_backend",
        "uploaded_at",
    )
    actions = ("action_rollback_to_selected_version", "action_force_recompute_snapshot")

    def file_size_kb(self, obj: InputFileUpload) -> str:
        return f"{(obj.file_size or 0) / 1024:.1f} KB"

    file_size_kb.short_description = "Size"

    def download_link(self, obj: InputFileUpload) -> str:
        url = reverse("admin:executive_mis_inputfileupload_download", args=[str(obj.pk)])
        return format_html('<a href="{}">Download XLSX</a>', url)

    download_link.short_description = "MinIO File"

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                "<uuid:upload_id>/download/",
                self.admin_site.admin_view(self.download_version_view),
                name="executive_mis_inputfileupload_download",
            )
        ]
        return custom + urls

    def download_version_view(self, request: HttpRequest, upload_id) -> HttpResponse:
        rec = InputFileUpload.objects.filter(pk=upload_id).first()
        if not rec:
            return HttpResponse("Upload record not found", status=404)
        storage = get_mis_storage()
        raw_bytes = storage.get_bytes(
            object_key=rec.minio_object_key,
            bucket=rec.minio_bucket or None,
            backend_override=rec.storage_backend,
        )
        fname = os.path.basename(rec.rel_path) or rec.original_filename
        resp = HttpResponse(raw_bytes, content_type=guess_excel_content_type(fname))
        resp["Content-Disposition"] = f'attachment; filename="{fname}"'
        return resp

    @admin.action(description="Rollback to selected historical upload version & rebuild period")
    def action_rollback_to_selected_version(self, request: HttpRequest, queryset):
        if queryset.count() != 1:
            self.message_user(
                request,
                "Please select exactly ONE upload version to roll back to.",
                level=messages.WARNING,
            )
            return
        rec = queryset.first()
        try:
            rollback_to_upload_version(rec, user=request.user)
            self.message_user(
                request,
                f"Rolled back [{rec.period_ym}] '{rec.rel_path}' to version from {rec.uploaded_at:%Y-%m-%d %H:%M}.",
                level=messages.SUCCESS,
            )
        except Exception as exc:
            self.message_user(request, f"Rollback failed: {exc}", level=messages.ERROR)

    @admin.action(description="Force recompute DashboardSnapshot for selected file's period")
    def action_force_recompute_snapshot(self, request: HttpRequest, queryset):
        periods = sorted({r.period_ym for r in queryset}) or [None]
        try:
            for pym in periods:
                recompute_dashboard_snapshot(period_ym=pym, user=request.user)
            self.message_user(
                request, "Recomputed DashboardSnapshot successfully.", level=messages.SUCCESS
            )
        except Exception as exc:
            self.message_user(request, f"Recompute failed: {exc}", level=messages.ERROR)


@admin.register(ParsedWorkbookData)
class ParsedWorkbookDataAdmin(admin.ModelAdmin):
    list_display = ("period_ym", "rel_path", "file_slot", "upload", "parsed_at")
    list_filter = ("period_ym", "file_slot")
    search_fields = ("period_ym", "rel_path", "file_slot")
    readonly_fields = ("upload", "period_ym", "file_slot", "rel_path", "parsed_at")


@admin.register(CrmRolloverOutput)
class CrmRolloverOutputAdmin(admin.ModelAdmin):
    list_display = ("period_ym", "ref_date", "active_week", "row_count", "updated_by", "updated_at")
    list_filter = ("period_ym",)
    readonly_fields = ("updated_at",)


@admin.register(DashboardSnapshot)
class DashboardSnapshotAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "default_ref_date",
        "products_count",
        "deviations_count",
        "computed_at",
        "triggered_by",
    )
    list_filter = ("period_ym",)
    readonly_fields = ("computed_at",)


@admin.register(Deviation4M)
class Deviation4MAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "entry_id",
        "mini_factory",
        "product_number",
        "category_4m",
        "status",
        "escalation",
        "responsible",
        "target_date",
        "updated_at_display",
        "updated_by",
    )
    list_filter = ("period_ym", "mini_factory", "category_4m", "status", "recoverable")
    search_fields = ("entry_id", "product_number", "product_name", "issues", "responsible")


@admin.register(DashboardCallout)
class DashboardCalloutAdmin(admin.ModelAdmin):
    list_display = ("period_ym", "callout_id", "section", "mf", "line", "date", "text", "created_by")
    list_filter = ("period_ym", "section", "mf")
    search_fields = ("callout_id", "text", "line")


@admin.register(ManpowerAction)
class ManpowerActionAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "emp_uid",
        "unit",
        "emp_no",
        "hr_status",
        "supervisor_action",
        "updated_by",
        "updated_at",
    )
    list_filter = ("period_ym", "unit")
    search_fields = ("emp_uid", "emp_no", "hr_status", "supervisor_action")


@admin.register(MisUserScope)
class MisUserScopeAdmin(admin.ModelAdmin):
    list_display = ("user", "full_name", "role", "assigned_mf", "assigned_shift", "updated_at")
    list_filter = ("role", "assigned_mf", "assigned_shift")
    search_fields = ("user__username", "full_name")


@admin.register(DailyPlanEntry)
class DailyPlanEntryAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "date",
        "mf",
        "line",
        "part",
        "shift_a",
        "shift_b",
        "shift_c",
        "total_qty",
        "source",
    )
    list_filter = ("period_ym", "mf", "source")
    search_fields = ("part", "name", "line", "plan_key")


@admin.register(ShiftActualEntry)
class ShiftActualEntryAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "date",
        "mf",
        "shift",
        "part",
        "plan_qty",
        "actual_qty",
        "workflow_status",
        "team_leader",
    )
    list_filter = ("period_ym", "mf", "shift", "workflow_status", "is_unplanned")
    search_fields = ("entry_key", "part", "name", "team_leader")


@admin.register(WorkflowAuditLog)
class WorkflowAuditLogAdmin(admin.ModelAdmin):
    list_display = (
        "period_ym",
        "created_at_iso",
        "item_type",
        "mf",
        "shift",
        "part",
        "action",
        "from_status",
        "to_status",
        "actor_role",
        "actor_name",
    )
    list_filter = ("period_ym", "item_type", "action", "actor_role", "mf")
    search_fields = ("item_key", "part", "actor_username", "actor_name", "remark")
    readonly_fields = ("id", "created_at_iso", "created_at")
