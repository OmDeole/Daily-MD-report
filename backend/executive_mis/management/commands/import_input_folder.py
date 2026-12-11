"""
One-command bootstrapper that imports an existing local `Input/` folder
(all `.xlsx` workbooks + optional SQLite `executive_mis.db` 4M/Callouts/ManpowerActions)
into MinIO + PostgreSQL and builds the active `DashboardSnapshot`.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Tuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from executive_mis.constants import (
    ALLOWED_EXCEL_EXTENSIONS,
    GENERATED_CRM_REL_PATH,
    resolve_upload_slot_and_rel_path,
)
from executive_mis.models import DashboardCallout, Deviation4M, ManpowerAction
from executive_mis.services import (
    ingest_uploaded_excel_files,
    recompute_dashboard_snapshot,
    sync_4m_deviations_to_minio,
)


class Command(BaseCommand):
    help = "Import existing Input/ Excel workbooks and SQLite registers into MinIO + PostgreSQL."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--input-dir",
            type=str,
            default="",
            help="Path to local Input folder (defaults to settings.MIS_INITIAL_INPUT_DIR).",
        )

    def handle(self, *args, **options) -> None:
        raw_dir = options.get("input_dir") or str(
            getattr(settings, "MIS_INITIAL_INPUT_DIR", "")
        )
        input_dir = Path(raw_dir).resolve()
        if not input_dir.is_dir():
            raise CommandError(f"Input directory does not exist: {input_dir}")

        self.stdout.write(f"Scanning Input folder: {input_dir}")

        # 1. Import existing SQLite `executive_mis.db` rows if present
        sqlite_path = input_dir / "executive_mis.db"
        if sqlite_path.is_file():
            self._import_legacy_sqlite(sqlite_path)

        # 2. Group Excel files by subfolder and ingest into MinIO + PostgreSQL
        batches_by_subfolder: dict[str, List[Tuple[str, bytes]]] = {}
        for path in sorted(input_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("~$"):
                continue
            if path.suffix.lower() not in ALLOWED_EXCEL_EXTENSIONS:
                continue
            if path.name.lower() == GENERATED_CRM_REL_PATH.lower():
                continue

            rel = path.relative_to(input_dir).as_posix()
            parent_sub = "" if "/" not in rel else rel.rsplit("/", 1)[0]
            try:
                resolve_upload_slot_and_rel_path(path.name, parent_sub)
            except ValueError as exc:
                self.stdout.write(self.style.WARNING(f"Skipping '{rel}': {exc}"))
                continue

            batches_by_subfolder.setdefault(parent_sub, []).append(
                (path.name, path.read_bytes())
            )

        total_imported = 0
        for subf, files_batch in batches_by_subfolder.items():
            recs, _ = ingest_uploaded_excel_files(
                files_with_bytes=files_batch,
                raw_subfolder=subf,
                user=None,
                recompute=False,
            )
            total_imported += len(recs)
            for r in recs:
                self.stdout.write(
                    f"  -> Stored [{r.file_slot}] {r.rel_path} ({r.row_count} rows) in {r.storage_backend}://{r.minio_bucket}/{r.minio_object_key}"
                )

        if Deviation4M.objects.exists():
            sync_4m_deviations_to_minio()

        payload, _ = recompute_dashboard_snapshot(regenerate_crm_xlsx=True)
        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {total_imported} workbooks and built DashboardSnapshot "
                f"(ref_date={payload['meta']['default_ref_date'] or '--'}, "
                f"products={len(payload['products'])}, "
                f"deviations={len(payload['deviations'])})."
            )
        )

    def _import_legacy_sqlite(self, sqlite_path: Path) -> None:
        conn = sqlite3.connect(str(sqlite_path))
        conn.row_factory = sqlite3.Row
        try:
            cur = conn.cursor()
            tables = {
                r[0]
                for r in cur.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                ).fetchall()
            }
            if "deviations" in tables:
                rows = cur.execute("SELECT * FROM deviations").fetchall()
                for r in rows:
                    Deviation4M.objects.update_or_create(
                        entry_id=r["Entry_ID"],
                        defaults={
                            "key": r["Key"],
                            "level": r["Level"],
                            "mini_factory": r["Mini_Factory"],
                            "product_number": r["Product_Number"],
                            "product_name": r["Product_Name"],
                            "category_4m": r["Category_4M"],
                            "issues": r["Issues"],
                            "action_taken": r["Action_Taken"],
                            "responsible": r["Responsible"],
                            "target_date": r["Target_Date"],
                            "recoverable": r["Recoverable"],
                            "escalation": r["Escalation"],
                            "status": r["Status"],
                            "updated_at_display": r["Updated_At"],
                        },
                    )
                self.stdout.write(f"  -> Imported {len(rows)} 4M deviations from SQLite")

            if "callouts" in tables:
                rows = cur.execute("SELECT * FROM callouts").fetchall()
                for r in rows:
                    DashboardCallout.objects.update_or_create(
                        id=r["id"],
                        defaults={
                            "section": r["section"],
                            "mf": r["mf"],
                            "line": r["line"],
                            "date": r["date"],
                            "text": r["text"],
                            "created_at_iso": r["created_at"],
                        },
                    )
                self.stdout.write(f"  -> Imported {len(rows)} callouts from SQLite")

            if "manpower_actions" in tables:
                rows = cur.execute("SELECT * FROM manpower_actions").fetchall()
                for r in rows:
                    ManpowerAction.objects.update_or_create(
                        emp_uid=r["emp_uid"],
                        defaults={
                            "unit": r["unit"],
                            "emp_no": r["emp_no"],
                            "hr_status": r["hr_status"] or "",
                            "supervisor_action": r["supervisor_action"] or "",
                        },
                    )
                self.stdout.write(f"  -> Imported {len(rows)} manpower actions from SQLite")
        finally:
            conn.close()
