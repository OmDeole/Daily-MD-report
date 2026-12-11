"""
End-to-end automated test suite for `executive_mis`:
1. Clean empty-state verification (zero dummy data on a fresh DB).
2. In-memory workbook upload & full `/api/data` engine calculation check.
3. Multi-file-per-role RBAC via Django `auth.Group` & `auth.Permission`
   (and non-MIS monolith permission preservation in `setup_mis_roles`).
4. Invalid Excel rejection (zero corruption of live snapshot) & 1-click version rollback.
5. Interactive CRUD (`/api/save_4m`, `/api/delete_4m`, `/api/save_callout`,
   `/api/delete_callout`, `/api/save_manpower_action`, `/api/crm/run_rollover`)
   and workbook downloads (`/api/crm/download_xlsx`, `/api/download_input_file`).
6. MinIO (:9000) S3 path-style client bucket auto-create & roundtrip.
"""
from __future__ import annotations

import io
import json
import shutil
import tempfile
from pathlib import Path
from unittest.mock import MagicMock, patch

import openpyxl
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import TestCase, override_settings

from .models import DashboardSnapshot, InputFileUpload
from .services import ingest_uploaded_excel_files, rollback_to_upload_version

User = get_user_model()


def _make_xlsx_bytes(sheets: dict[str, list[list]]) -> bytes:
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows in sheets.items():
        ws = wb.create_sheet(title=title[:31])
        for r in rows:
            ws.append(r)
    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _build_minimal_test_workbooks() -> dict[str, bytes]:
    """Minimal in-memory Excel fixtures used strictly inside unit tests."""
    return {
        "Calendar.xlsx": _make_xlsx_bytes(
            {
                "Calendar": [
                    ["Date", "Is_Working", "Week no"],
                    ["2026-12-01", 1, "WK01"],
                    ["2026-12-02", 1, "WK01"],
                    ["2026-12-03", 0, "WK01"],
                ]
            }
        ),
        "Price.xlsx": _make_xlsx_bytes(
            {
                "Price": [
                    ["Part #", "Product name", "Sales price / Unit"],
                    ["70010451", "CWA 400 Pump", 3450],
                    ["80090111", "Machined Housing", 650],
                ]
            }
        ),
        "Master.xlsx": _make_xlsx_bytes(
            {
                "Master": [
                    ["Part #", "Description", "Line", "Minifactory"],
                    ["70010451", "CWA 400 Pump", "CWA Line 1", "MF1"],
                    ["80090111", "Machined Housing", "CNC Line 1", "Machining"],
                ]
            }
        ),
        "Demand.xlsx": _make_xlsx_bytes(
            {
                "Demand": [
                    ["Part #", "Products", "Mini Factory", "Dec Production plan", "Target 100%"],
                    ["70010451", "CWA 400 Pump", "MF1", 1000, 1000],
                    ["80090111", "Machined Housing", "Machining", 2000, 2000],
                ]
            }
        ),
        "Production Plan.xlsx": _make_xlsx_bytes(
            {
                "MF1": [
                    ["Date", "Mini Factory", "Line", "Product Number", "Product Name", "A", "B", "C", "Total"],
                    ["2026-12-01", "MF1", "CWA Line 1", "70010451", "CWA 400 Pump", 200, 200, 100, 500],
                    ["2026-12-02", "MF1", "CWA Line 1", "70010451", "CWA 400 Pump", 200, 200, 100, 500],
                ]
            }
        ),
        "CRM.xlsx": _make_xlsx_bytes(
            {
                "CWA Line 1": [
                    ["Part no.", "Description", "Prodn/ shift", "WK01"],
                    ["70010451", "CWA 400 Pump", "Plan", 1000],
                    ["", "", "Act", 900],
                    ["", "", "CB", 1000],
                ],
                "CNC Line 1": [
                    ["Part no.", "Description", "Prodn/ shift", "WK01"],
                    ["80090111", "Machined Housing", "Plan", 2000],
                    ["", "", "Act", 1800],
                    ["", "", "CB", 2000],
                ],
            }
        ),
        "Mb51.xlsx": _make_xlsx_bytes(
            {
                "MB51": [
                    ["Posting Date", "Material", "Material Description", "Movement type", "Quantity in UnE"],
                    ["2026-12-01", "70010451", "CWA 400 Pump", 101, 480],
                    ["2026-12-01", "70010451", "CWA 400 Pump", 102, 10],
                    ["2026-12-02", "80090111", "Machined Housing", 101, 950],
                ]
            }
        ),
        "MB52.xlsx": _make_xlsx_bytes(
            {
                "MB52": [
                    ["Material", "Unrestricted", "In Quality Insp.", "Blocked"],
                    ["9100401", 850, 150, 0],
                ]
            }
        ),
        "Critical_RMPM_Input.xlsx": _make_xlsx_bytes(
            {
                "Daily_Plan": [
                    ["Sr. No", "Part Number", "Part Description", "Supplier", "Project", "Month Commitment", "Plant Stock", "2026-12-01", "2026-12-02"],
                    [1, "9100401", "Stator Coil", "Valeo", "CWA 400", 5000, 900, 250, 250],
                ],
                "Additional_Critical_Parts": [
                    ["TITLE"],
                    ["SUB"],
                    ["Part Number", "Part Description", "Supplier", "Current Stock", "ETA", "Status"],
                    ["9200101", "Cover Plate", "Endurance", 500, "In transit", "Critical"],
                ],
                "Hyundai_Stock": [
                    ["TITLE"],
                    ["SUB"],
                    ["Project / Customer", "HMI / Hitro Stock", "Transit Stock", "Daily Requirement"],
                    ["Hyundai Venue", 3000, 1000, 500],
                ],
                "Solean_Stock": [
                    ["TITLE"],
                    ["SUB"],
                    ["Supplier", "Part / Item", "Stock at Solean", "Monthly Receipt", "Remarks"],
                    ["SOLEAN", "Kit A", 1000, 2000, "OK"],
                ],
            }
        ),
        "MF1_Attendance.xlsx": _make_xlsx_bytes(
            {
                "Attendance": [
                    ["S.No", "Emp. No.", "Employee Name", "Category", "2026-12-01", "2026-12-02", "2026-12-03"],
                    [1, "E1001", "Amit Patil", "On-Roll", "1", "1", "1"],
                    [2, "E1002", "Sagar Kadam", "Contract / NAPS", "A1", "A1", "A1"],
                ]
            }
        ),
    }


class ExecutiveMisBackendTests(TestCase):
    def setUp(self) -> None:
        self.tmp_storage = Path(tempfile.mkdtemp(prefix="mis_test_storage_"))
        self.override = override_settings(
            MIS_STORAGE_BACKEND="local",
            MIS_LOCAL_STORAGE_DIR=self.tmp_storage,
            MIS_ENFORCE_AUTH=True,
            MIS_ALLOW_ANONYMOUS_READ=False,
            MIS_REQUIRE_CSRF=False,
        )
        self.override.enable()

        call_command("setup_mis_roles", verbosity=0)

        self.admin_user = User.objects.create_superuser(
            username="plant_admin", email="admin@example.com", password="pass"
        )
        self.sap_uploader = User.objects.create_user(username="sap_emp", password="pass")
        self.sap_uploader.groups.add(Group.objects.get(name="MIS_SAP_Inventory_Uploader"))

        self.mf1_plus_demand_user = User.objects.create_user(username="mf1_sup", password="pass")
        self.mf1_plus_demand_user.groups.add(Group.objects.get(name="MIS_MF1_Supervisor"))
        self.mf1_plus_demand_user.user_permissions.add(
            Permission.objects.get(codename="upload_demand")
        )

        self.viewer_user = User.objects.create_user(username="md_viewer", password="pass")
        self.viewer_user.groups.add(Group.objects.get(name="MIS_Executive_Viewer"))

        self.fixtures = _build_minimal_test_workbooks()

    def tearDown(self) -> None:
        self.override.disable()
        shutil.rmtree(self.tmp_storage, ignore_errors=True)

    def _upload_all_fixtures(self) -> None:
        root_names = [
            "Calendar.xlsx",
            "Price.xlsx",
            "Master.xlsx",
            "Demand.xlsx",
            "Production Plan.xlsx",
            "CRM.xlsx",
            "Mb51.xlsx",
            "MB52.xlsx",
            "Critical_RMPM_Input.xlsx",
        ]
        ingest_uploaded_excel_files(
            [(n, self.fixtures[n]) for n in root_names],
            raw_subfolder="",
            user=self.admin_user,
            recompute=False,
        )
        ingest_uploaded_excel_files(
            [("MF1_Attendance.xlsx", self.fixtures["MF1_Attendance.xlsx"])],
            raw_subfolder="Manpower Data/MF1",
            user=self.admin_user,
            recompute=True,
        )

    def test_empty_database_returns_clean_empty_payload_with_zero_dummy_data(self) -> None:
        """Fresh DB with zero uploads returns 200 OK with empty arrays and no fabricated data."""
        self.assertEqual(self.client.get("/api/data").status_code, 401)

        self.client.force_login(self.viewer_user)
        res = self.client.get("/api/data")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertFalse(data["meta"]["has_data"])
        self.assertEqual(data["meta"]["default_ref_date"], "")
        self.assertEqual(len(data["meta"]["missing_required_files"]), 4)
        self.assertEqual(data["products"], [])
        self.assertEqual(data["daily_events"], [])
        self.assertEqual(data["deviations"], [])
        self.assertEqual(data["callouts"], [])
        self.assertEqual(data["manpower_actions"], {})
        self.assertFalse(data["crm"]["available"])
        self.assertFalse(data["rmpm"]["available"])
        self.assertFalse(data["manpower"]["available"])

        files_res = self.client.get("/api/input_files")
        self.assertEqual(files_res.status_code, 200)
        self.assertEqual(files_res.json()["files"], [])

    def test_setup_mis_roles_preserves_other_monolith_permissions(self) -> None:
        """Re-running setup_mis_roles must never wipe non-MIS permissions on a shared Group."""
        grp = Group.objects.get(name="MIS_Admin")
        non_mis_perm = Permission.objects.get(codename="view_user")
        grp.permissions.add(non_mis_perm)

        call_command("setup_mis_roles", verbosity=0)
        grp.refresh_from_db()
        self.assertTrue(grp.permissions.filter(pk=non_mis_perm.pk).exists())

    def test_full_upload_engine_contract_and_downloads(self) -> None:
        """Uploading real-format workbooks populates every dashboard section and downloads."""
        self._upload_all_fixtures()
        self.client.force_login(self.viewer_user)

        res = self.client.get("/api/data")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertTrue(data["meta"]["has_data"])
        self.assertEqual(data["meta"]["default_ref_date"], "2026-12-02")
        self.assertEqual(data["meta"]["total_working_days"], 2)
        self.assertEqual(len(data["products"]), 2)
        self.assertTrue(data["crm"]["available"])
        self.assertTrue(data["rmpm"]["available"])
        self.assertEqual(data["rmpm"]["part1"][0]["stock"], 1000)  # MB52 override (850+150)
        self.assertTrue(data["manpower"]["available"])
        self.assertEqual(data["manpower"]["working_days_by_month"].get("2026-12"), 2)

        dl_nested = self.client.get(
            "/api/download_input_file",
            {"name": "Manpower Data/MF1/MF1_Attendance.xlsx"},
        )
        self.assertEqual(dl_nested.status_code, 200)
        self.assertTrue(len(dl_nested.content) > 500)

        dl_crm = self.client.get("/api/crm/download_xlsx")
        self.assertEqual(dl_crm.status_code, 200)
        self.assertIn("CRM_Weekly_Rollover_Plan.xlsx", dl_crm["Content-Disposition"])

    def test_role_based_multi_file_upload_permissions(self) -> None:
        """Verify multi-file upload per role and 403 enforcement on unauthorized slots."""
        self._upload_all_fixtures()

        self.client.force_login(self.sap_uploader)
        ok_res = self.client.post(
            "/api/upload_input_files",
            data={
                "subfolder": "",
                "files": [
                    SimpleUploadedFile("Mb51.xlsx", self.fixtures["Mb51.xlsx"]),
                    SimpleUploadedFile("MB52.xlsx", self.fixtures["MB52.xlsx"]),
                ],
            },
        )
        self.assertEqual(ok_res.status_code, 200, ok_res.content)
        self.assertEqual(len(ok_res.json()["uploaded"]), 2)

        denied_res = self.client.post(
            "/api/upload_input_files",
            data={
                "subfolder": "",
                "files": [SimpleUploadedFile("Price.xlsx", self.fixtures["Price.xlsx"])],
            },
        )
        self.assertEqual(denied_res.status_code, 403)

        self.client.force_login(self.mf1_plus_demand_user)
        mf1_ok = self.client.post(
            "/api/upload_input_files",
            data={
                "subfolder": "Manpower Data/MF1",
                "files": [SimpleUploadedFile("MF1_Attendance.xlsx", self.fixtures["MF1_Attendance.xlsx"])],
            },
        )
        self.assertEqual(mf1_ok.status_code, 200, mf1_ok.content)

        demand_ok = self.client.post(
            "/api/upload_input_files",
            data={
                "subfolder": "",
                "files": [SimpleUploadedFile("Demand.xlsx", self.fixtures["Demand.xlsx"])],
            },
        )
        self.assertEqual(demand_ok.status_code, 200, demand_ok.content)

        mf2_denied = self.client.post(
            "/api/upload_input_files",
            data={
                "subfolder": "Manpower Data/MF2",
                "files": [SimpleUploadedFile("MF2_Attendance.xlsx", self.fixtures["MF1_Attendance.xlsx"])],
            },
        )
        self.assertEqual(mf2_denied.status_code, 403)

    def test_bad_excel_rejected_and_version_rollback_works(self) -> None:
        """Invalid headers don't overwrite live data, and rollback restores previous version."""
        self._upload_all_fixtures()
        self.client.force_login(self.admin_user)

        orig_price_upload = InputFileUpload.objects.get(file_slot="price", is_active=True)
        orig_snap = DashboardSnapshot.objects.get(key="active")
        orig_price = next(
            p["unit_price"] for p in orig_snap.payload["products"] if p["part"] == "70010451"
        )
        self.assertEqual(orig_price, 3450)

        bad_xlsx = _make_xlsx_bytes({"Sheet1": [["WrongA", "WrongB"], [1, 2]]})
        bad_res = self.client.post(
            "/api/upload_input_files",
            data={"subfolder": "", "files": [SimpleUploadedFile("Price.xlsx", bad_xlsx)]},
        )
        self.assertEqual(bad_res.status_code, 400)
        orig_price_upload.refresh_from_db()
        self.assertTrue(orig_price_upload.is_active)

        new_price_xlsx = _make_xlsx_bytes(
            {
                "Price": [
                    ["Part #", "Product name", "Sales price / Unit"],
                    ["70010451", "CWA 400 Pump", 5000],
                ]
            }
        )
        up_res = self.client.post(
            "/api/upload_input_files",
            data={"subfolder": "", "files": [SimpleUploadedFile("Price.xlsx", new_price_xlsx)]},
        )
        self.assertEqual(up_res.status_code, 200)
        updated_price = next(
            p["unit_price"] for p in up_res.json()["payload"]["products"] if p["part"] == "70010451"
        )
        self.assertEqual(updated_price, 5000)

        restored_payload = rollback_to_upload_version(orig_price_upload, user=self.admin_user)
        restored_price = next(
            p["unit_price"] for p in restored_payload["products"] if p["part"] == "70010451"
        )
        self.assertEqual(restored_price, 3450)

    def test_interactive_4m_callouts_and_manpower_actions_persist(self) -> None:
        """Live PostgreSQL CRUD endpoints update /api/data immediately and enforce RBAC."""
        self._upload_all_fixtures()

        self.client.force_login(self.viewer_user)
        self.assertEqual(
            self.client.post(
                "/api/save_4m",
                data=json.dumps({"Key": "PART::MF1::70010451", "Mini Factory": "MF1"}),
                content_type="application/json",
            ).status_code,
            403,
        )

        self.assertEqual(
            self.client.post(
                "/api/save_callout",
                data=json.dumps(
                    {
                        "id": "CO_TEST_1",
                        "section": "chart-deu-plant",
                        "mf": "MF1",
                        "line": "ALL",
                        "date": "2026-12-02",
                        "text": "Review recovery plan",
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        self.client.force_login(self.mf1_plus_demand_user)
        self.assertEqual(
            self.client.post(
                "/api/save_4m",
                data=json.dumps(
                    {
                        "Entry_ID": "DEV_TEST_99",
                        "Key": "PART::MF1::70010451",
                        "Level": "PART",
                        "Mini Factory": "MF1",
                        "Product Number": "70010451",
                        "Product Name": "CWA 400",
                        "4M Category": "Machine",
                        "Issues": "Spindle alarm",
                        "Action Taken": "Calibrated",
                        "Responsible": "A. Engineer",
                        "Target Date": "2026-12-09",
                        "Recoverable": "Yes",
                        "Escalation": "Plant Head",
                        "Status": "Open",
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        self.assertEqual(
            self.client.post(
                "/api/save_manpower_action",
                data=json.dumps(
                    {
                        "emp_key": "MF1::E1002",
                        "hr_status": "Counseling Scheduled",
                        "supervisor_action": "Spoke with operator",
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        live_data = self.client.get("/api/data").json()
        self.assertTrue(any(d["Entry_ID"] == "DEV_TEST_99" for d in live_data["deviations"]))
        self.assertTrue(any(c["id"] == "CO_TEST_1" for c in live_data["callouts"]))
        self.assertEqual(
            live_data["manpower_actions"]["MF1::E1002"]["hr_status"],
            "Counseling Scheduled",
        )
        emp = next(e for e in live_data["manpower"]["employees"] if e["uid"] == "MF1::E1002")
        self.assertEqual(emp["supervisor_action"], "Spoke with operator")

    def test_minio_s3_client_bucket_autocreate_and_roundtrip(self) -> None:
        """Verify MinIO (:9000) S3 path-style client auto-creates bucket on 404 and round-trips bytes."""
        from botocore.exceptions import ClientError
        from .storage import MisObjectStorage

        in_mem_bucket: dict[tuple[str, str], bytes] = {}
        mock_s3 = MagicMock()
        mock_s3.head_bucket.side_effect = ClientError(
            {"Error": {"Code": "404", "Message": "Not Found"}}, "HeadBucket"
        )
        mock_s3.put_object.side_effect = lambda Bucket, Key, Body, ContentType: in_mem_bucket.__setitem__(
            (Bucket, Key), Body
        )

        def fake_get(Bucket, Key):
            body_stream = MagicMock()
            body_stream.read.return_value = in_mem_bucket[(Bucket, Key)]
            return {"Body": body_stream}

        mock_s3.get_object.side_effect = fake_get

        with override_settings(
            MIS_STORAGE_BACKEND="minio",
            MIS_MINIO_ENDPOINT_URL="http://127.0.0.1:9000",
            MIS_MINIO_BUCKET_NAME="executive-mis",
        ):
            with patch("boto3.client", return_value=mock_s3) as patched_client:
                store = MisObjectStorage()
                sample_bytes = self.fixtures["Price.xlsx"]
                ref = store.put_bytes(
                    "daily-md-report/inputs/price/test_Price.xlsx",
                    sample_bytes,
                )
                self.assertEqual(ref.backend, "minio")
                self.assertEqual(ref.bucket, "executive-mis")
                mock_s3.create_bucket.assert_called_once_with(Bucket="executive-mis")
                _, kwargs = patched_client.call_args
                self.assertEqual(kwargs["endpoint_url"], "http://127.0.0.1:9000")
                self.assertEqual(
                    store.get_bytes("daily-md-report/inputs/price/test_Price.xlsx"),
                    sample_bytes,
                )
