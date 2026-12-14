"""
PostgreSQL models for Executive Production Summary II & RMPM (`executive_mis`),
scoped by Monthly Reporting Period (`period_ym = "YYYY-MM"`).

Architecture:
1. `ReportingPeriod` tracks all created/active monthly databases across years.
2. `InputFileUpload` archives raw uploaded `.xlsx` files in MinIO under
   `<prefix>/periods/<period_ym>/...` with SHA-256, uploader, and active version flags.
3. `ParsedWorkbookData` stores JSONB sheet rows per active upload in PostgreSQL.
4. `CrmRolloverOutput` persists computed CRM Weekly Rollover outputs per period in PostgreSQL.
5. `DashboardSnapshot` stores the precomputed `/api/data?period=YYYY-MM` payload per period.
6. `Deviation4M`, `DashboardCallout`, and `ManpowerAction` store per-month interactive registers.
"""
from __future__ import annotations

import uuid
from django.conf import settings
from django.db import models

from .constants import ALL_INPUT_MODEL_PERMISSIONS


class ReportingPeriod(models.Model):
    """Registry of monthly databases (`YYYY-MM`, e.g. `2026-12`, `2027-01`)."""

    period_ym = models.CharField(max_length=7, primary_key=True)
    year = models.IntegerField(db_index=True)
    month = models.IntegerField()
    label = models.CharField(max_length=32)
    file_count = models.IntegerField(default=0)
    has_crm_rollover = models.BooleanField(default=False)
    has_data = models.BooleanField(default=False)
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_created_periods",
    )
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-year", "-month"]
        verbose_name = "MIS Monthly Reporting Period"
        verbose_name_plural = "MIS Monthly Reporting Periods"

    def to_frontend_dict(self) -> dict:
        return {
            "period_ym": self.period_ym,
            "year": self.year,
            "month": self.month,
            "label": self.label,
            "created_at": self.created_at.isoformat() if self.created_at else "",
            "updated_at": self.updated_at.isoformat() if self.updated_at else "",
            "file_count": self.file_count,
            "has_crm_rollover": 1 if self.has_crm_rollover else 0,
            "has_data": 1 if self.has_data else 0,
        }

    def __str__(self) -> str:
        return f"{self.label} ({self.period_ym}) — {self.file_count} files"


class InputFileUpload(models.Model):
    """
    Versioned registry of every uploaded (or system-generated) Excel workbook in MinIO,
    partitioned by `period_ym`.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    period_ym = models.CharField(max_length=7, db_index=True, default="2026-12")
    file_slot = models.CharField(max_length=64, db_index=True)
    subfolder = models.CharField(max_length=128, blank=True, default="")
    rel_path = models.CharField(
        max_length=255,
        db_index=True,
        help_text="Virtual path relative to period folder (e.g. 'Mb51.xlsx' or 'Manpower Data/MF1/MF1_Attendance.xlsx')",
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
            models.Index(fields=["period_ym", "file_slot", "is_active"]),
            models.Index(fields=["period_ym", "rel_path", "is_active"]),
        ]
        permissions = ALL_INPUT_MODEL_PERMISSIONS
        verbose_name = "MIS Input / Generated Excel File"
        verbose_name_plural = "MIS Input & Generated Excel Files"

    def __str__(self) -> str:
        state = "ACTIVE" if self.is_active else "ARCHIVED"
        return f"[{self.period_ym}][{state}] {self.rel_path} ({self.file_slot})"


class ParsedWorkbookData(models.Model):
    """Normalized JSONB representation of an uploaded workbook for fast synchronous recomputes."""

    upload = models.OneToOneField(
        InputFileUpload,
        on_delete=models.CASCADE,
        related_name="parsed_data",
    )
    period_ym = models.CharField(max_length=7, db_index=True, default="2026-12")
    file_slot = models.CharField(max_length=64, db_index=True)
    rel_path = models.CharField(max_length=255, db_index=True)
    sheets_aoa = models.JSONField(default=dict)
    parsed_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Parsed Workbook JSONB Dataset"
        verbose_name_plural = "Parsed Workbook JSONB Datasets"

    def __str__(self) -> str:
        return f"ParsedData<[{self.period_ym}] {self.rel_path}>"


class CrmRolloverOutput(models.Model):
    """
    Persisted CRM Weekly Rollover calculation output per month in PostgreSQL
    (replaces generating `CRM_Weekly_Rollover_Plan.xlsx` files on disk).
    """

    period_ym = models.CharField(max_length=7, unique=True, db_index=True)
    ref_date = models.CharField(max_length=16, blank=True, default="")
    active_week = models.IntegerField(default=0)
    row_count = models.IntegerField(default=0)
    meta_json = models.JSONField(default=dict)
    summary_rows_json = models.JSONField(default=list)
    daily_plan_rows_json = models.JSONField(default=list)
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_crm_rollovers",
    )

    class Meta:
        ordering = ["-period_ym"]
        verbose_name = "CRM Weekly Rollover DB Output"
        verbose_name_plural = "CRM Weekly Rollover DB Outputs"

    def __str__(self) -> str:
        return f"CrmRollover<{self.period_ym} rows={self.row_count} ref={self.ref_date}>"


class DashboardSnapshot(models.Model):
    """Precomputed dashboard payload per `period_ym` returned by `GET /api/data?period=YYYY-MM`."""

    period_ym = models.CharField(max_length=7, unique=True, db_index=True, default="2026-12")
    payload = models.JSONField(default=dict)
    default_ref_date = models.CharField(max_length=16, blank=True, default="")
    products_count = models.IntegerField(default=0)
    deviations_count = models.IntegerField(default=0)
    computed_at = models.DateTimeField(auto_now=True)
    triggered_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="mis_triggered_snapshots",
    )

    class Meta:
        ordering = ["-period_ym"]
        verbose_name = "Dashboard Precomputed Snapshot"
        verbose_name_plural = "Dashboard Precomputed Snapshots"

    def __str__(self) -> str:
        return f"Snapshot<{self.period_ym} products={self.products_count} ref={self.default_ref_date}>"


class Deviation4M(models.Model):
    """Per-month 4M Deviation & Escalation Register."""

    period_ym = models.CharField(max_length=7, db_index=True, default="2026-12")
    entry_id = models.CharField(max_length=128, db_index=True)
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
        constraints = [
            models.UniqueConstraint(
                fields=["period_ym", "entry_id"], name="uniq_mis_4m_period_entry"
            )
        ]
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
        return f"[{self.period_ym}] {self.entry_id} ({self.mini_factory} / {self.product_number})"


class DashboardCallout(models.Model):
    """Per-month Executive Callout Notes attached to charts."""

    period_ym = models.CharField(max_length=7, db_index=True, default="2026-12")
    callout_id = models.CharField(max_length=128, db_index=True)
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
        constraints = [
            models.UniqueConstraint(
                fields=["period_ym", "callout_id"], name="uniq_mis_callout_period_id"
            )
        ]
        verbose_name = "Dashboard Callout Note"
        verbose_name_plural = "Dashboard Callout Notes"

    def to_frontend_dict(self) -> dict:
        return {
            "id": self.callout_id,
            "section": self.section,
            "mf": self.mf,
            "line": self.line,
            "date": self.date,
            "text": self.text,
            "created_at": self.created_at_iso,
        }

    def __str__(self) -> str:
        return f"[{self.period_ym}] {self.callout_id} ({self.section})"


class ManpowerAction(models.Model):
    """Per-month Chronic Absenteeism HR Status & Supervisor Action."""

    period_ym = models.CharField(max_length=7, db_index=True, default="2026-12")
    emp_uid = models.CharField(max_length=128, db_index=True)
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
        ordering = ["-period_ym", "unit", "emp_no"]
        constraints = [
            models.UniqueConstraint(
                fields=["period_ym", "emp_uid"], name="uniq_mis_mp_action_period_emp"
            )
        ]
        verbose_name = "Manpower HR / Supervisor Action"
        verbose_name_plural = "Manpower HR / Supervisor Actions"

    def __str__(self) -> str:
        return f"[{self.period_ym}] {self.emp_uid} (HR: {self.hr_status or '--'})"
