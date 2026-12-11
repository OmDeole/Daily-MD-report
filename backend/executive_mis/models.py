"""
PostgreSQL models for Executive Production Summary II & RMPM (`executive_mis`).

Architecture:
1. Raw uploaded & generated `.xlsx` files live in MinIO (`InputFileUpload` tracks
   object key, SHA-256, uploader, active version, and permissions).
2. Parsed sheet data per active workbook lives in `ParsedWorkbookData.sheets_aoa` (JSONB)
   so synchronous recomputes don't need to re-download 15 Excel files from MinIO.
3. Precomputed dashboard output lives in `DashboardSnapshot.payload` (JSONB) for
   instantaneous `GET /api/data`.
4. Interactive live registers (`Deviation4M`, `DashboardCallout`, `ManpowerAction`)
   are first-class PostgreSQL tables merged dynamically on `GET /api/data`.
"""
from __future__ import annotations

import uuid
from django.conf import settings
from django.db import models

from .constants import ALL_INPUT_MODEL_PERMISSIONS


class InputFileUpload(models.Model):
    """
    Versioned registry of every uploaded (or system-generated) Excel workbook in MinIO.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    file_slot = models.CharField(max_length=64, db_index=True)
    subfolder = models.CharField(max_length=128, blank=True, default="")
    rel_path = models.CharField(
        max_length=255,
        db_index=True,
        help_text="Virtual path relative to /Input (e.g. 'Mb51.xlsx' or 'Manpower Data/MF1/MF1_Attendance.xlsx')",
    )
    original_filename = models.CharField(max_length=255)
    storage_backend = models.CharField(max_length=32, default="minio")
    minio_bucket = models.CharField(max_length=128, blank=True, default="")
    minio_object_key = models.CharField(max_length=512)
    file_size = models.BigIntegerField(default=0)
    sha256 = models.CharField(max_length=64, blank=True, default="")
    sheet_names = models.JSONField(default=list, blank=True)
    row_count = models.IntegerField(default=0)
    is_active = models.BooleanField(default=True, db_index=True)
    is_generated = models.BooleanField(default=False, db_index=True)
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_uploaded_files",
    )
    uploaded_at = models.DateTimeField(auto_now_add=True, db_index=True)
    notes = models.TextField(blank=True, default="")

    class Meta:
        ordering = ["-uploaded_at"]
        indexes = [
            models.Index(fields=["file_slot", "is_active"]),
            models.Index(fields=["rel_path", "is_active"]),
        ]
        permissions = ALL_INPUT_MODEL_PERMISSIONS
        verbose_name = "MIS Input / Generated Excel File"
        verbose_name_plural = "MIS Input & Generated Excel Files"

    def __str__(self) -> str:
        state = "ACTIVE" if self.is_active else "ARCHIVED"
        return f"[{state}] {self.rel_path} ({self.file_slot}) @ {self.uploaded_at:%Y-%m-%d %H:%M}"


class ParsedWorkbookData(models.Model):
    """
    Normalized JSONB representation (`{"SheetNames": [...], "Sheets": {"Sheet1": [[...]]}}`)
    of an uploaded Excel workbook so synchronous recomputes read straight from PostgreSQL.
    """

    upload = models.OneToOneField(
        InputFileUpload,
        on_delete=models.CASCADE,
        related_name="parsed_data",
    )
    file_slot = models.CharField(max_length=64, db_index=True)
    rel_path = models.CharField(max_length=255, db_index=True)
    sheets_aoa = models.JSONField(default=dict)
    parsed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Parsed Workbook JSONB Dataset"
        verbose_name_plural = "Parsed Workbook JSONB Datasets"

    def __str__(self) -> str:
        return f"ParsedData<{self.rel_path} ({self.file_slot})>"


class DashboardSnapshot(models.Model):
    """
    Precomputed dashboard payload returned by `GET /api/data` (merged with live
    `Deviation4M`, `DashboardCallout`, and `ManpowerAction` tables).
    """

    key = models.CharField(max_length=32, unique=True, default="active")
    payload = models.JSONField(default=dict)
    default_ref_date = models.CharField(max_length=16, blank=True, default="")
    computed_at = models.DateTimeField(auto_now=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_triggered_snapshots",
    )

    class Meta:
        verbose_name = "Dashboard Precomputed Snapshot"
        verbose_name_plural = "Dashboard Precomputed Snapshots"

    def __str__(self) -> str:
        return f"Snapshot<{self.key} ref={self.default_ref_date} @ {self.computed_at:%Y-%m-%d %H:%M:%S}>"


class Deviation4M(models.Model):
    """
    4M Deviation & Escalation Register (replaces SQLite `deviations` table).
    """

    entry_id = models.CharField(max_length=128, primary_key=True)
    key = models.CharField(max_length=255, db_index=True)
    level = models.CharField(max_length=32, default="PART")
    mini_factory = models.CharField(max_length=64, db_index=True)
    product_number = models.CharField(max_length=128, default="ALL")
    product_name = models.CharField(max_length=255, blank=True, default="")
    category_4m = models.CharField(max_length=64, default="Machine")
    issues = models.TextField(blank=True, default="")
    action_taken = models.TextField(blank=True, default="")
    responsible = models.CharField(max_length=255, blank=True, default="")
    target_date = models.CharField(max_length=32, blank=True, default="")
    recoverable = models.CharField(max_length=16, default="Yes")
    escalation = models.CharField(max_length=128, default="None")
    status = models.CharField(max_length=64, default="Open")
    updated_at_display = models.CharField(max_length=32)
    updated_at = models.DateTimeField(auto_now=True, db_index=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_4m_updates",
    )

    class Meta:
        ordering = ["-updated_at_display", "-updated_at"]
        verbose_name = "4M Deviation & Escalation"
        verbose_name_plural = "4M Deviations & Escalations"

    def to_frontend_dict(self) -> dict:
        return {
            "Entry_ID": self.entry_id,
            "Key": self.key,
            "Level": self.level,
            "Mini Factory": self.mini_factory,
            "Product Number": self.product_number,
            "Product Name": self.product_name,
            "4M Category": self.category_4m,
            "Issues": self.issues,
            "Action Taken": self.action_taken,
            "Responsible": self.responsible,
            "Target Date": self.target_date,
            "Recoverable": self.recoverable,
            "Escalation": self.escalation,
            "Status": self.status,
            "Updated At": self.updated_at_display,
        }

    def __str__(self) -> str:
        return f"{self.entry_id} [{self.mini_factory} / {self.product_number}] ({self.status})"


class DashboardCallout(models.Model):
    """
    Executive Callout Notes attached to charts (replaces SQLite `callouts` table).
    """

    id = models.CharField(max_length=128, primary_key=True)
    section = models.CharField(max_length=128, default="chart-deu-plant")
    mf = models.CharField(max_length=64, default="ALL")
    line = models.CharField(max_length=128, default="ALL")
    date = models.CharField(max_length=32, blank=True, default="")
    text = models.TextField(blank=True, default="")
    created_at_iso = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_callouts",
    )

    class Meta:
        ordering = ["-created_at_iso", "-created_at"]
        verbose_name = "Dashboard Callout Note"
        verbose_name_plural = "Dashboard Callout Notes"

    def to_frontend_dict(self) -> dict:
        return {
            "id": self.id,
            "section": self.section,
            "mf": self.mf,
            "line": self.line,
            "date": self.date,
            "text": self.text,
            "created_at": self.created_at_iso,
        }

    def __str__(self) -> str:
        return f"{self.id} ({self.section} - {self.date})"


class ManpowerAction(models.Model):
    """
    Chronic Absenteeism HR Status & Supervisor Action (replaces SQLite `manpower_actions` table).
    """

    emp_uid = models.CharField(max_length=128, primary_key=True)
    unit = models.CharField(max_length=64, db_index=True)
    emp_no = models.CharField(max_length=64)
    hr_status = models.TextField(blank=True, default="")
    supervisor_action = models.TextField(blank=True, default="")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_manpower_actions",
    )

    class Meta:
        ordering = ["unit", "emp_no"]
        verbose_name = "Manpower HR / Supervisor Action"
        verbose_name_plural = "Manpower HR / Supervisor Actions"

    def __str__(self) -> str:
        return f"{self.emp_uid} (HR: {self.hr_status or '--'})"
