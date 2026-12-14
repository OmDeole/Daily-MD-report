"""
One-command bootstrapper that imports an existing local `Input/` folder
(either a single period folder `--period 2026-12` OR a multi-period `Input/Periods/<YYYY-MM>/`
directory tree) into MinIO + PostgreSQL without seeding any dummy data.
"""
from __future__ import annotations

import sqlite3
from pathlib import Path
from typing import List, Tuple

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from executive_mis.constants import (
    ALLOWED_EXCEL_EXTENSIONS,
    is_valid_period_ym,
    match_required_input_file,
    normalize_period_ym,
)
from executive_mis.models import DashboardCallout, Deviation4M, ManpowerAction
from executive_mis.services import (
    ingest_uploaded_excel_files,
    recompute_dashboard_snapshot,
    register_period,
    sync_4m_deviations_to_minio,
)


class Command(BaseCommand):
    help = "Import real Excel workbooks (and optional legacy SQLite rows) into MinIO + PostgreSQL."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "--input-dir",
            type=str,
            default="",
            help="Path to local Input folder (defaults to settings.MIS_INITIAL_INPUT_DIR).",
        )
        parser.add_argument(
            "--period",
            type=str,
            default="",
            help="Target period YYYY-MM when importing a flat Input folder (defaults to current/default period).",
        )

    def handle(self, *args, **options) -> None:
        raw_dir = options.get("input_dir") or str(
            getattr(settings, "MIS_INITIAL_INPUT_DIR", "")
        )
        input_dir = Path(raw_dir).resolve()
        if not input_dir.is_dir():
            raise CommandError(f"Input directory does not exist: {input_dir}")

        periods_subdir = input_dir / "Periods"
        if periods_subdir.is_dir() and not options.get("period"):
            period_dirs = [
                (d.name, d)
                for d in sorted(periods_subdir.iterdir())
                if d.is_dir() and is_valid_period_ym(d.name)
            ]
            if period_dirs:
                for pym, pdir in period_dirs:
                    self._import_single_period_dir(pdir, pym)
                return

        target_ym = normalize_period_ym(options.get("period"))
        self._import_single_period_dir(input_dir, target_ym)

    def _import_single_period_dir(self, period_dir: Path, period_ym: str) -> None:
        self.stdout.write(f"Scanning [{period_ym}] Input folder: {period_dir}")
        register_period(period_ym)

        sqlite_path = period_dir / "executive_mis.db"
        if sqlite_path.is_file():
            self._import_legacy_sqlite(sqlite_path, period_ym)

        files_with_bytes: List[Tuple[str, bytes]] = []
        rel_paths: List[str] = []

        for path in sorted(period_dir.rglob("*")):
            if not path.is_file() or path.name.startswith("~$"):
                continue
            if "Periods/" in path.relative_to(period_dir).as_posix():
                continue
            if path.suffix.lower() not in ALLOWED_EXCEL_EXTENSIONS:
                continue

            rel = path.relative_to(period_dir).as_posix()
            match = match_required_input_file(path.name, rel_path=rel)
            if not match.matched:
                self.stdout.write(self.style.WARNING(f"  Skipping '{rel}': {match.reason}"))
                continue

            files_with_bytes.append((path.name, path.read_bytes()))
            rel_paths.append(rel)

        created_recs = []
        if files_with_bytes:
            created_recs, _, _, _ = ingest_uploaded_excel_files(
                files_with_bytes=files_with_bytes,
                period_ym=period_ym,
                rel_paths=rel_paths,
                user=None,
                recompute=False,
            )
            for r in created_recs:
                self.stdout.write(
                    f"  -> Stored [{period_ym}][{r.file_slot}] {r.rel_path} ({r.row_count} rows)"
                )

        if Deviation4M.objects.filter(period_ym=period_ym).exists():
            sync_4m_deviations_to_minio(period_ym)

        payload, _ = recompute_dashboard_snapshot(period_ym=period_ym, update_crm_db=True)
        self.stdout.write(
            self.style.SUCCESS(
                f"[{period_ym}] Imported {len(created_recs)} workbooks -> "
                f"ref_date={payload['meta']['default_ref_date'] or '--'}, "
                f"products={len(payload['products'])}, "
                f"deviations={len(payload['deviations'])}."
            )
        )

    def _import_legacy_sqlite(self, sqlite_path: Path, period_ym: str) -> None:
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
                        period_ym=period_ym,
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
                        period_ym=period_ym,
                        callout_id=r["id"],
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
                        period_ym=period_ym,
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
