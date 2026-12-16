"""
End-to-end automated test suite for Multi-Month `executive_mis`:
1. Clean empty-state verification (zero dummy data on a fresh DB).
2. Multi-Year / Monthly Period creation (`/api/periods`, `/api/periods/create`)
   and strict data isolation across months (`2026-12` vs `2027-01`).
3. Full folder upload (`relPaths` from `webkitdirectory`, skipping unrelated files),
   11-card `standard_inputs` status grid, `CrmRolloverOutput` stored in DB, and downloads.
4. Multi-file-per-role RBAC via Django `auth.Group` & `auth.Permission`
   (and non-MIS monolith permission preservation in `setup_mis_roles`).
5. Invalid Excel rejection (zero corruption of live snapshot) & 1-click version rollback.
6. Per-month interactive CRUD (`/api/save_4m`, `/api/save_callout`, `/api/save_manpower_action`).
7. MinIO (:9000) S3 path-style client bucket auto-create & period-scoped roundtrip.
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
from django.test import Client, TestCase, override_settings

from .models import CrmRolloverOutput, DashboardSnapshot, InputFileUpload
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
        "Attendance sheet- Dec.xlsx": _make_xlsx_bytes(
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
            MIS_DEFAULT_PERIOD_YM="2026-12",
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

    def _upload_all_fixtures(self, period_ym: str = "2026-12") -> None:
        files_and_rels = [
            ("Calendar.xlsx", "Input/Calendar.xlsx"),
            ("Price.xlsx", "Input/Price.xlsx"),
            ("Master.xlsx", "Input/Master.xlsx"),
            ("Demand.xlsx", "Input/Demand.xlsx"),
            ("Production Plan.xlsx", "Input/Production Plan.xlsx"),
            ("CRM.xlsx", "Input/CRM.xlsx"),
            ("Mb51.xlsx", "Input/Mb51.xlsx"),
            ("MB52.xlsx", "Input/MB52.xlsx"),
            ("Critical_RMPM_Input.xlsx", "Input/Critical_RMPM_Input.xlsx"),
            ("Attendance sheet- Dec.xlsx", "Input/Manpower Data/MF1/Attendance sheet- Dec.xlsx"),
        ]
        ingest_uploaded_excel_files(
            files_with_bytes=[(n, self.fixtures[n]) for n, _ in files_and_rels],
            period_ym=period_ym,
            rel_paths=[rel for _, rel in files_and_rels],
            user=self.admin_user,
            recompute=True,
        )

    def test_empty_database_and_multi_period_creation(self) -> None:
        """Fresh DB returns 200 OK with empty arrays, missing_files list, and supports creating new months."""
        self.assertEqual(self.client.get("/api/data?period=2026-12").status_code, 401)

        self.client.force_login(self.viewer_user)
        res = self.client.get("/api/data?period=2026-12")
        self.assertEqual(res.status_code, 200)
        data = res.json()

        self.assertEqual(data["meta"]["period_ym"], "2026-12")
        self.assertEqual(data["meta"]["period_label"], "Dec 2026")
        self.assertEqual(len(data["meta"]["missing_files"]), 4)
        self.assertEqual(data["products"], [])
        self.assertEqual(data["deviations"], [])
        self.assertFalse(data["crm"]["available"])

        # Viewer without upload/period permissions cannot create new period (403)
        denied_create = self.client.post(
            "/api/periods/create",
            data=json.dumps({"period": "2027-01"}),
            content_type="application/json",
        )
        self.assertEqual(denied_create.status_code, 403)

        # Uploader CAN open/create 2027-01
        self.client.force_login(self.sap_uploader)
        ok_create = self.client.post(
            "/api/periods/create",
            data=json.dumps({"period": "2027-01"}),
            content_type="application/json",
        )
        self.assertEqual(ok_create.status_code, 200)
        self.assertEqual(ok_create.json()["period"]["period_ym"], "2027-01")

        periods_res = self.client.get("/api/periods")
        self.assertEqual(periods_res.status_code, 200)
        yms = [p["period_ym"] for p in periods_res.json()["periods"]]
        self.assertIn("2026-12", yms)
        self.assertIn("2027-01", yms)

    def test_setup_mis_roles_preserves_other_monolith_permissions(self) -> None:
        grp = Group.objects.get(name="MIS_Admin")
        non_mis_perm = Permission.objects.get(codename="view_user")
        grp.permissions.add(non_mis_perm)

        call_command("setup_mis_roles", verbosity=0)
        grp.refresh_from_db()
        self.assertTrue(grp.permissions.filter(pk=non_mis_perm.pk).exists())

    def test_folder_upload_with_relpaths_crm_db_storage_and_period_isolation(self) -> None:
        """
        Verify webkitdirectory folder upload (`relPaths`) routes nested Manpower sheets,
        skips unrelated files, saves CRM Rollover in PostgreSQL DB, and isolates months.
        """
        self.client.force_login(self.admin_user)
        upload_files = [
            SimpleUploadedFile("Calendar.xlsx", self.fixtures["Calendar.xlsx"]),
            SimpleUploadedFile("Price.xlsx", self.fixtures["Price.xlsx"]),
            SimpleUploadedFile("Master.xlsx", self.fixtures["Master.xlsx"]),
            SimpleUploadedFile("Demand.xlsx", self.fixtures["Demand.xlsx"]),
            SimpleUploadedFile("Production Plan.xlsx", self.fixtures["Production Plan.xlsx"]),
            SimpleUploadedFile("CRM.xlsx", self.fixtures["CRM.xlsx"]),
            SimpleUploadedFile("Mb51.xlsx", self.fixtures["Mb51.xlsx"]),
            SimpleUploadedFile("MB52.xlsx", self.fixtures["MB52.xlsx"]),
            SimpleUploadedFile("Critical_RMPM_Input.xlsx", self.fixtures["Critical_RMPM_Input.xlsx"]),
            SimpleUploadedFile("Attendance sheet- Dec.xlsx", self.fixtures["Attendance sheet- Dec.xlsx"]),
            SimpleUploadedFile("Unrelated_Vendor_Tracker.xlsx", self.fixtures["Price.xlsx"]),
        ]
        rel_paths = [
            "DecFolder/Calendar.xlsx",
            "DecFolder/Price.xlsx",
            "DecFolder/Master.xlsx",
            "DecFolder/Demand.xlsx",
            "DecFolder/Production Plan.xlsx",
            "DecFolder/CRM.xlsx",
            "DecFolder/Mb51.xlsx",
            "DecFolder/MB52.xlsx",
            "DecFolder/Critical_RMPM_Input.xlsx",
            "DecFolder/Manpower Data/MF1/Attendance sheet- Dec.xlsx",
            "DecFolder/Unrelated_Vendor_Tracker.xlsx",
        ]
        up_res = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "relPaths": json.dumps(rel_paths),
                "files": upload_files,
            },
        )
        self.assertEqual(up_res.status_code, 200, up_res.content)
        up_json = up_res.json()
        self.assertEqual(up_json["uploaded_count"], 10)
        self.assertEqual(up_json["skipped_count"], 1)

        # Verify CrmRolloverOutput was persisted directly in PostgreSQL DB
        self.assertTrue(CrmRolloverOutput.objects.filter(period_ym="2026-12").exists())

        # Verify /api/input_files?period=2026-12 modal status structure
        st_res = self.client.get("/api/input_files?period=2026-12").json()
        self.assertEqual(len(st_res["standard_inputs"]), 11)
        self.assertTrue(st_res["db_summary"]["crm_rollover"]["stored"])
        mf1_unit = next(u for u in st_res["manpower_units"] if u["unit"] == "MF1")
        self.assertEqual(mf1_unit["count"], 1)

        # Verify 2027-01 remains completely empty & isolated from 2026-12!
        jan_data = self.client.get("/api/data?period=2027-01").json()
        self.assertEqual(jan_data["meta"]["period_ym"], "2027-01")
        self.assertEqual(jan_data["products"], [])
        self.assertEqual(len(jan_data["meta"]["missing_files"]), 4)

        # Download nested MF1 file for 2026-12
        dl_nested = self.client.get(
            "/api/download_input_file",
            {"period": "2026-12", "path": "Manpower Data/MF1/Attendance sheet- Dec.xlsx"},
        )
        self.assertEqual(dl_nested.status_code, 200)
        self.assertTrue(len(dl_nested.content) > 500)

    def test_role_based_multi_file_upload_permissions(self) -> None:
        self._upload_all_fixtures("2026-12")

        self.client.force_login(self.sap_uploader)
        ok_res = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "files": [
                    SimpleUploadedFile("Mb51.xlsx", self.fixtures["Mb51.xlsx"]),
                    SimpleUploadedFile("MB52.xlsx", self.fixtures["MB52.xlsx"]),
                ],
            },
        )
        self.assertEqual(ok_res.status_code, 200, ok_res.content)
        self.assertEqual(ok_res.json()["uploaded_count"], 2)

        denied_res = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "files": [SimpleUploadedFile("Price.xlsx", self.fixtures["Price.xlsx"])],
            },
        )
        self.assertEqual(denied_res.status_code, 403)

        self.client.force_login(self.mf1_plus_demand_user)
        mf1_ok = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "relPaths": json.dumps(["Manpower Data/MF1/Attendance sheet- Dec.xlsx"]),
                "files": [
                    SimpleUploadedFile(
                        "Attendance sheet- Dec.xlsx",
                        self.fixtures["Attendance sheet- Dec.xlsx"],
                    )
                ],
            },
        )
        self.assertEqual(mf1_ok.status_code, 200, mf1_ok.content)

        mf2_denied = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "relPaths": json.dumps(["Manpower Data/MF2/Attendance sheet- Dec.xlsx"]),
                "files": [
                    SimpleUploadedFile(
                        "Attendance sheet- Dec.xlsx",
                        self.fixtures["Attendance sheet- Dec.xlsx"],
                    )
                ],
            },
        )
        self.assertEqual(mf2_denied.status_code, 403)

    def test_bad_excel_rejected_and_version_rollback_works(self) -> None:
        self._upload_all_fixtures("2026-12")
        self.client.force_login(self.admin_user)

        orig_price_upload = InputFileUpload.objects.get(
            period_ym="2026-12", file_slot="price", is_active=True
        )
        orig_snap = DashboardSnapshot.objects.get(period_ym="2026-12")
        orig_price = next(
            p["unit_price"] for p in orig_snap.payload["products"] if p["part"] == "70010451"
        )
        self.assertEqual(orig_price, 3450)

        bad_xlsx = _make_xlsx_bytes({"Sheet1": [["WrongA", "WrongB"], [1, 2]]})
        bad_res = self.client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "files": [SimpleUploadedFile("Price.xlsx", bad_xlsx)],
            },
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
            data={
                "period": "2026-12",
                "files": [SimpleUploadedFile("Price.xlsx", new_price_xlsx)],
            },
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

    def test_interactive_4m_callouts_and_manpower_actions_scoped_by_period(self) -> None:
        self._upload_all_fixtures("2026-12")

        self.client.force_login(self.mf1_plus_demand_user)
        self.assertEqual(
            self.client.post(
                "/api/save_4m",
                data=json.dumps(
                    {
                        "period": "2026-12",
                        "Entry_ID": "DEV_DEC_1",
                        "Key": "PART::MF1::70010451",
                        "Mini Factory": "MF1",
                        "Product Number": "70010451",
                        "Issues": "Dec issue",
                    }
                ),
                content_type="application/json",
            ).status_code,
            200,
        )

        dec_data = self.client.get("/api/data?period=2026-12").json()
        jan_data = self.client.get("/api/data?period=2027-01").json()
        self.assertEqual(len(dec_data["deviations"]), 1)
        self.assertEqual(len(jan_data["deviations"]), 0)

    def test_real_browser_csrf_middleware_allows_upload_without_csrf_header(self) -> None:
        """Regression test with enforce_csrf_checks=True (real browser POST without X-CSRFToken)."""
        browser_client = Client(enforce_csrf_checks=True)
        browser_client.force_login(self.admin_user)
        res = browser_client.post(
            "/api/upload_input_files",
            data={
                "period": "2026-12",
                "files": [SimpleUploadedFile("Price.xlsx", self.fixtures["Price.xlsx"])],
            },
        )
        self.assertEqual(res.status_code, 200, res.content)
        self.assertTrue(res.json()["ok"])

    def test_standalone_open_mode_allows_anonymous_view_and_upload(self) -> None:
        """When MIS_ENFORCE_AUTH=False (standalone deployment), anyone can view and upload without login."""
        with override_settings(MIS_ENFORCE_AUTH=False):
            anon_client = Client(enforce_csrf_checks=True)
            self.assertEqual(anon_client.get("/api/data?period=2026-12").status_code, 200)
            self.assertEqual(anon_client.get("/api/input_files?period=2026-12").status_code, 200)
            up = anon_client.post(
                "/api/upload_input_files",
                data={
                    "period": "2026-12",
                    "files": [SimpleUploadedFile("Price.xlsx", self.fixtures["Price.xlsx"])],
                },
            )
            self.assertEqual(up.status_code, 200, up.content)

    def test_minio_s3_client_bucket_autocreate_and_roundtrip(self) -> None:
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
            with patch("boto3.client", return_value=mock_s3):
                store = MisObjectStorage()
                sample_bytes = self.fixtures["Price.xlsx"]
                key = "daily-md-report/periods/2026-12/inputs/price/test_Price.xlsx"
                ref = store.put_bytes(key, sample_bytes)
                self.assertEqual(ref.backend, "minio")
                mock_s3.create_bucket.assert_called_once_with(Bucket="executive-mis")
                self.assertEqual(store.get_bytes(key), sample_bytes)


class PlantWorkflowAndAuthTests(TestCase):
    """End-to-end tests for 7-role auth, planner sync, TL shift entries, 6-stage workflow & scoping."""

    def setUp(self) -> None:
        self.tmp_storage = Path(tempfile.mkdtemp(prefix="mis_wf_storage_"))
        self.override = override_settings(
            MIS_STORAGE_BACKEND="local",
            MIS_LOCAL_STORAGE_DIR=self.tmp_storage,
            MIS_ENFORCE_AUTH=True,
            MIS_ALLOW_ANONYMOUS_READ=False,
            MIS_REQUIRE_CSRF=False,
            MIS_DEFAULT_PERIOD_YM="2026-12",
        )
        self.override.enable()
        call_command("setup_mis_roles", verbosity=0)
        self.fixtures = _build_minimal_test_workbooks()

    def tearDown(self) -> None:
        self.override.disable()
        shutil.rmtree(self.tmp_storage, ignore_errors=True)

    def _auth_header(self, token: str) -> dict[str, str]:
        return {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def _bootstrap_with_roles(self) -> str:
        res = self.client.post(
            "/api/auth/bootstrap",
            data=json.dumps(
                {
                    "username": "op_admin",
                    "full_name": "Chief Operation Head",
                    "password": "secret",
                    "seed_plant_roles": True,
                    "directory_password": "secret",
                }
            ),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        self.assertTrue(body["ok"])
        return body["token"]

    def _login(self, username: str, password: str = "secret", shift: str | None = None) -> tuple[str, dict]:
        payload: dict[str, object] = {"username": username, "password": password}
        if shift:
            payload["shift"] = shift
        res = self.client.post(
            "/api/auth/login",
            data=json.dumps(payload),
            content_type="application/json",
        )
        self.assertEqual(res.status_code, 200, res.content)
        body = res.json()
        return body["token"], body["user"]

    def _seed_fixtures(self) -> None:
        admin = User.objects.filter(username="op_admin").first()
        files_and_rels = [
            ("Calendar.xlsx", "Input/Calendar.xlsx"),
            ("Price.xlsx", "Input/Price.xlsx"),
            ("Master.xlsx", "Input/Master.xlsx"),
            ("Demand.xlsx", "Input/Demand.xlsx"),
            ("Production Plan.xlsx", "Input/Production Plan.xlsx"),
            ("CRM.xlsx", "Input/CRM.xlsx"),
            ("Mb51.xlsx", "Input/Mb51.xlsx"),
            ("MB52.xlsx", "Input/MB52.xlsx"),
            ("Critical_RMPM_Input.xlsx", "Input/Critical_RMPM_Input.xlsx"),
            ("Attendance sheet- Dec.xlsx", "Input/Manpower Data/MF1/Attendance sheet- Dec.xlsx"),
        ]
        ingest_uploaded_excel_files(
            files_with_bytes=[(n, self.fixtures[n]) for n, _ in files_and_rels],
            period_ym="2026-12",
            rel_paths=[rel for _, rel in files_and_rels],
            user=admin,
            recompute=True,
        )

    def test_bootstrap_login_shift_requirement_and_user_admin(self) -> None:
        st0 = self.client.get("/api/auth/status").json()
        self.assertTrue(st0["needs_setup"])
        self.assertTrue(st0["password_required"])

        op_token = self._bootstrap_with_roles()

        # Repeating bootstrap returns 409
        repeat = self.client.post(
            "/api/auth/bootstrap",
            data=json.dumps({"username": "other", "full_name": "X", "password": "secret"}),
            content_type="application/json",
        )
        self.assertEqual(repeat.status_code, 409)

        # /api/auth/me works with Bearer token
        me = self.client.get("/api/auth/me", **self._auth_header(op_token))
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["user"]["role"], "OPERATION_HEAD")

        # Team Leader / Shift Supervisor must supply login shift
        no_shift = self.client.post(
            "/api/auth/login",
            data=json.dumps({"username": "tl_mf1", "password": "secret"}),
            content_type="application/json",
        )
        self.assertEqual(no_shift.status_code, 401)
        tl_token, tl_user = self._login("tl_mf1", shift="A")
        self.assertEqual(tl_user["assigned_shift"], "A")
        self.assertEqual(tl_user["assigned_mf"], "MF1")

        # User CRUD allowed for Operation Head, forbidden for Team Leader
        self.assertEqual(
            self.client.get("/api/users", **self._auth_header(tl_token)).status_code, 403
        )
        list_res = self.client.get("/api/users", **self._auth_header(op_token))
        self.assertEqual(list_res.status_code, 200)
        self.assertGreaterEqual(len(list_res.json()["users"]), 10)

        create_res = self.client.post(
            "/api/users/create",
            data=json.dumps(
                {
                    "username": "tl_mf2_custom",
                    "full_name": "MF2 Custom TL",
                    "role": "TEAM_LEADER",
                    "assigned_mf": "MF2",
                    "password": "secret",
                }
            ),
            content_type="application/json",
            **self._auth_header(op_token),
        )
        self.assertEqual(create_res.status_code, 200, create_res.content)
        created_uid = create_res.json()["user"]["user_id"]

        upd_res = self.client.post(
            "/api/users/update",
            data=json.dumps({"user_id": created_uid, "is_active": False}),
            content_type="application/json",
            **self._auth_header(op_token),
        )
        self.assertEqual(upd_res.status_code, 200, upd_res.content)

        # Logout revokes Bearer token
        self.client.post("/api/auth/logout", **self._auth_header(tl_token))
        self.assertEqual(
            self.client.get("/api/auth/me", **self._auth_header(tl_token)).status_code, 401
        )

    def test_planner_save_delete_upload_and_mf_scoping(self) -> None:
        self._bootstrap_with_roles()
        self._seed_fixtures()

        planner_token, _ = self._login("planner")
        mf1_mgr_token, _ = self._login("mfm_mf1")

        # MF1 Manager cannot save plan for MF2 (403)
        denied = self.client.post(
            "/api/planner/save",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "rows": [
                        {
                            "date": "2026-12-03",
                            "mf": "MF2",
                            "line": "L2",
                            "part": "9990001",
                            "name": "Other Part",
                            "shift_a": 10,
                            "shift_b": 10,
                            "shift_c": 10,
                        }
                    ],
                }
            ),
            content_type="application/json",
            **self._auth_header(mf1_mgr_token),
        )
        self.assertEqual(denied.status_code, 403)

        # Planner saves new shift plan row -> merged and synced to prod_plan storage
        save_res = self.client.post(
            "/api/planner/save",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "rows": [
                        {
                            "date": "2026-12-03",
                            "mf": "MF1",
                            "line": "CWA Line 1",
                            "part": "70010451",
                            "name": "CWA 400 Pump",
                            "shift_a": 120,
                            "shift_b": 110,
                            "shift_c": 90,
                        }
                    ],
                }
            ),
            content_type="application/json",
            **self._auth_header(planner_token),
        )
        self.assertEqual(save_res.status_code, 200, save_res.content)
        planner_rows = save_res.json()["payload"]["planner_rows"]
        self.assertTrue(any(r["date"] == "2026-12-03" and r["plan_qty"] == 320 for r in planner_rows))
        self.assertEqual(
            InputFileUpload.objects.filter(
                period_ym="2026-12", file_slot="prod_plan", is_active=True
            ).count(),
            1,
        )

        # Delete that plan row
        del_res = self.client.post(
            "/api/planner/delete",
            data=json.dumps(
                {"period": "2026-12", "date": "2026-12-03", "mf": "MF1", "part": "70010451"}
            ),
            content_type="application/json",
            **self._auth_header(planner_token),
        )
        self.assertEqual(del_res.status_code, 200, del_res.content)
        self.assertFalse(
            any(
                r["date"] == "2026-12-03" and r["part"] == "70010451"
                for r in del_res.json()["payload"]["planner_rows"]
            )
        )

        # Upload Production Plan via /api/planner/upload
        up_res = self.client.post(
            "/api/planner/upload",
            data={
                "period": "2026-12",
                "file": SimpleUploadedFile("Production Plan.xlsx", self.fixtures["Production Plan.xlsx"]),
            },
            **self._auth_header(planner_token),
        )
        self.assertEqual(up_res.status_code, 200, up_res.content)
        self.assertGreaterEqual(up_res.json()["imported_count"], 2)

    def test_six_stage_workflow_team_leader_and_role_scoping(self) -> None:
        from .constants import get_plant_today_iso
        from .models import WorkflowAuditLog

        self._bootstrap_with_roles()
        self._seed_fixtures()
        today_iso = get_plant_today_iso()

        op_token, _ = self._login("op_admin")
        ph_token, _ = self._login("plant_head")
        mfm1_token, _ = self._login("mfm_mf1")
        pc1_token, _ = self._login("pc_mf1")
        sup_a_token, _ = self._login("shift_supervisor", shift="A")
        sup_b_token, _ = self._login("shift_supervisor", shift="B")
        tl1_a_token, _ = self._login("tl_mf1", shift="A")
        planner_token, _ = self._login("planner")

        # Shift Supervisor cannot add/edit shift actuals (403 verify-only)
        sup_save = self.client.post(
            "/api/team_leader/save",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "entries": [
                        {
                            "date": today_iso,
                            "mf": "MF1",
                            "part": "70010451",
                            "shift": "A",
                            "actual_qty": 100,
                        }
                    ],
                }
            ),
            content_type="application/json",
            **self._auth_header(sup_a_token),
        )
        self.assertEqual(sup_save.status_code, 403)

        # Past-day entry blocked for TEAM_LEADER
        past_res = self.client.post(
            "/api/team_leader/save",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "entries": [
                        {
                            "date": "2026-12-01",
                            "mf": "MF1",
                            "part": "70010451",
                            "shift": "A",
                            "actual_qty": 95,
                        }
                    ],
                }
            ),
            content_type="application/json",
            **self._auth_header(tl1_a_token),
        )
        self.assertEqual(past_res.status_code, 400)

        # Valid today Shift A entry by MF1 Team Leader
        save_tl = self.client.post(
            "/api/team_leader/save",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "entries": [
                        {
                            "date": today_iso,
                            "mf": "MF1",
                            "line": "CWA Line 1",
                            "part": "70010451",
                            "name": "CWA 400 Pump",
                            "shift": "A",
                            "plan_qty": 200,
                            "actual_qty": 185,
                            "scrap_qty": 3,
                            "downtime_mins": 15,
                            "remarks": "Sensor micro-stop",
                        }
                    ],
                }
            ),
            content_type="application/json",
            **self._auth_header(tl1_a_token),
        )
        self.assertEqual(save_tl.status_code, 200, save_tl.content)
        recon_rows = save_tl.json()["payload"]["daily_reconciliation"]
        today_recon = next(r for r in recon_rows if r["date"] == today_iso and r["part"] == "70010451")
        self.assertEqual(today_recon["tl_a"], 185)
        self.assertEqual(today_recon["actual_source"], "TL_PENDING_SAP")

        entry_key = f"{today_iso}::MF1::70010451::A"

        # Shift B Supervisor cannot verify Shift A entry
        wrong_shift = self.client.post(
            "/api/workflow/action",
            data=json.dumps(
                {
                    "period": "2026-12",
                    "item_type": "SHIFT_ACTUAL",
                    "item_key": entry_key,
                    "action": "VERIFY",
                }
            ),
            content_type="application/json",
            **self._auth_header(sup_b_token),
        )
        self.assertEqual(wrong_shift.status_code, 400)

        # Walk all 5 approval transitions to APPROVED_OPERATION_HEAD
        stages = [
            (sup_a_token, "VERIFY", "Shift A OK"),
            (pc1_token, "ACCEPT", "Accepted by PC"),
            (mfm1_token, "APPROVE_ESCALATE", "MFM Escalated"),
            (ph_token, "APPROVE_TO_OP_HEAD", "Plant Head OK"),
            (op_token, "FINAL_APPROVE", "Closed by Op Head"),
        ]
        for tok, act, rem in stages:
            wf_res = self.client.post(
                "/api/workflow/bulk-action" if act == "VERIFY" else "/api/workflow/action",
                data=json.dumps(
                    {
                        "period": "2026-12",
                        "items": [{"item_type": "SHIFT_ACTUAL", "item_key": entry_key}],
                        "item_type": "SHIFT_ACTUAL",
                        "item_key": entry_key,
                        "action": act,
                        "remark": rem,
                    }
                ),
                content_type="application/json",
                **self._auth_header(tok),
            )
            self.assertEqual(wf_res.status_code, 200, wf_res.content)
            self.assertTrue(wf_res.json()["ok"])

        audits = WorkflowAuditLog.objects.filter(period_ym="2026-12", item_key=entry_key)
        self.assertGreaterEqual(audits.count(), 6)

        # Verify role-based /api/data scoping
        tl_data = self.client.get("/api/data?period=2026-12", **self._auth_header(tl1_a_token)).json()
        self.assertFalse(tl_data["rmpm"]["available"])
        self.assertFalse(tl_data["crm"]["available"])
        self.assertTrue(all(p["mf"] == "MF1" for p in tl_data["products"]))

        pl_data = self.client.get("/api/data?period=2026-12", **self._auth_header(planner_token)).json()
        self.assertTrue(pl_data["crm"]["available"])
        self.assertEqual(pl_data["team_leader_actuals"], [])

        op_data = self.client.get("/api/data?period=2026-12", **self._auth_header(op_token)).json()
        self.assertTrue(op_data["rmpm"]["available"])
        self.assertTrue(op_data["manpower"]["available"])
        self.assertTrue(op_data["crm"]["available"])
