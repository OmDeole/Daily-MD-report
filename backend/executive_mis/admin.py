"""
Django Admin registration for `executive_mis` with:
- Full upload audit log (who uploaded which Excel file, SHA-256, MinIO object key, row count)
- 1-click Rollback to any previous Excel upload version in MinIO
- 1-click Force Recompute of `DashboardSnapshot`
- Direct download of any current or historical Excel file from MinIO
"""
from __future__ import annotations

import os
from django.contrib import admin, messages
from django.http import HttpRequest, HttpResponse
from django.urls import path, reverse
from django.utils.html import format_html

from .models import (
    DashboardCallout,
    DashboardSnapshot,
    Deviation4M,
    InputFileUpload,
    ManpowerAction,
    ParsedWorkbookData,
)
from .services import recompute_dashboard_snapshot, rollback_to_upload_version
from .storage import get_mis_storage, guess_excel_content_type


@admin.register(InputFileUpload)
class InputFileUploadAdmin(admin.ModelAdmin):
    list_display = (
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
    list_filter = ("is_active", "is_generated", "file_slot", "storage_backend")
    search_fields = ("rel_path", "original_filename", "minio_object_key", "sha256")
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

    @admin.action(description="Rollback to selected historical upload version & rebuild dashboard")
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
                f"Rolled back '{rec.rel_path}' to version from {rec.uploaded_at:%Y-%m-%d %H:%M} and rebuilt dashboard snapshot.",
                level=messages.SUCCESS,
            )
        except Exception as exc:
            self.message_user(request, f"Rollback failed: {exc}", level=messages.ERROR)

    @admin.action(description="Force recompute DashboardSnapshot from active files")
    def action_force_recompute_snapshot(self, request: HttpRequest, queryset):
        try:
            recompute_dashboard_snapshot(user=request.user)
            self.message_user(
                request, "Recomputed DashboardSnapshot successfully.", level=messages.SUCCESS
            )
        except Exception as exc:
            self.message_user(request, f"Recompute failed: {exc}", level=messages.ERROR)


@admin.register(ParsedWorkbookData)
class ParsedWorkbookDataAdmin(admin.ModelAdmin):
    list_display = ("rel_path", "file_slot", "upload", "parsed_at")
    list_filter = ("file_slot",)
    search_fields = ("rel_path", "file_slot")
    readonly_fields = ("upload", "file_slot", "rel_path", "parsed_at")


@admin.register(DashboardSnapshot)
class DashboardSnapshotAdmin(admin.ModelAdmin):
    list_display = ("key", "default_ref_date", "computed_at", "triggered_by")
    readonly_fields = ("computed_at",)


@admin.register(Deviation4M)
class Deviation4MAdmin(admin.ModelAdmin):
    list_display = (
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
    list_filter = ("mini_factory", "category_4m", "status", "recoverable", "escalation")
    search_fields = ("entry_id", "product_number", "product_name", "issues", "responsible")


@admin.register(DashboardCallout)
class DashboardCalloutAdmin(admin.ModelAdmin):
    list_display = ("id", "section", "mf", "line", "date", "text", "created_by", "created_at")
    list_filter = ("section", "mf")
    search_fields = ("id", "text", "line")


@admin.register(ManpowerAction)
class ManpowerActionAdmin(admin.ModelAdmin):
    list_display = ("emp_uid", "unit", "emp_no", "hr_status", "supervisor_action", "updated_by", "updated_at")
    list_filter = ("unit",)
    search_fields = ("emp_uid", "emp_no", "hr_status", "supervisor_action")
