# Executive Production Summary II & RMPM — Django Backend (`executive_mis`)

Drop-in Django backend for the **Daily-MD-report** React frontend (`src/`).  
The React frontend remains **100% unchanged** — all `/api/*` paths and JSON contracts match the TypeScript engine (including commit `7056945`).

---

## Architecture (PostgreSQL + MinIO `:9000` + Django Groups/Permissions)

1. **MinIO (`:9000` S3 API, `:9001` Console) — Raw & Generated Excel Archive**
   - Every uploaded `.xlsx` / `.xls` / `.xlsm` / `.csv` is stored in MinIO under:
     `daily-md-report/inputs/<file_slot>/<YYYY-MM>/<uuid>_<filename>.xlsx`
   - System-generated workbooks (`CRM_Weekly_Rollover_Plan.xlsx` and `Executive_4M_Deviation_Log.xlsx`) are stored under `daily-md-report/generated/`.
   - Keeping raw workbooks in MinIO preserves an immutable audit trail, enables downloads in the **Input Folder & DB** modal, and supports **1-click version rollback** in Django Admin.

2. **PostgreSQL — Multi-Month Period Registry + Parsed JSONB + CRM Rollover DB + Live Registers**
   - `ReportingPeriod`: Tracks monthly databases (`YYYY-MM`, e.g. `2026-12`, `2027-01`) across years.
   - `InputFileUpload`: Period-scoped file slot, virtual `rel_path`, MinIO bucket/object key (`periods/<period_ym>/...`), SHA-256, uploader (`AUTH_USER_MODEL`), timestamp, `is_active`.
   - `ParsedWorkbookData`: Normalized `{"SheetNames": [...], "Sheets": {...}}` JSONB per active upload so synchronous recomputes read straight from PostgreSQL.
   - `CrmRolloverOutput`: Persists computed CRM Weekly Rollover outputs directly in PostgreSQL per period (no `CRM_Weekly_Rollover_Plan.xlsx` file generated on disk).
   - `DashboardSnapshot`: Precomputed `build_strict_data()` payload per `period_ym`. Recomputed synchronously on upload under a PostgreSQL transaction advisory lock (`pg_advisory_xact_lock`).
   - `Deviation4M`, `DashboardCallout`, `ManpowerAction`: Per-month live interactive registers merged dynamically on `GET /api/data?period=YYYY-MM`.

3. **Role-Based File Upload Permissions (`django.contrib.auth` `Group` + `Permission`)**
   - Each Excel file slot has its own Django permission on `InputFileUpload`.
   - Assign **one or multiple permissions** to any **Django `Group`** (role) or directly to an individual **`User`** (`user_permissions`) so one person can upload multiple specific files while being blocked (`403`) from all others.

---

## Merging into Your Existing Django Monolith (5 Steps)

### 1. Copy the app & ensure Python packages are installed
Copy `backend/executive_mis/` into your monolith's apps directory and ensure your monolith virtualenv has:
```bash
pip install boto3 openpyxl xlrd
```
*(Django and `psycopg` / `psycopg2` are already in your monolith.)*

### 2. Add `executive_mis` and `MIS_*` settings to your monolith's `settings.py`
```python
INSTALLED_APPS = [
    # ... existing monolith apps ...
    "executive_mis",
]

# Allow full-folder uploads (up to 300 files / 120 MB payload, 30 MB per file)
DATA_UPLOAD_MAX_NUMBER_FILES = 300
DATA_UPLOAD_MAX_MEMORY_SIZE = 120 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024

# --- Executive MIS Storage (MinIO S3 API on :9000) ---
MIS_STORAGE_BACKEND = "minio"
MIS_MINIO_ENDPOINT_URL = "http://127.0.0.1:9000"
MIS_MINIO_ACCESS_KEY = "YOUR_MINIO_ACCESS_KEY"
MIS_MINIO_SECRET_KEY = "YOUR_MINIO_SECRET_KEY"
MIS_MINIO_BUCKET_NAME = "executive-mis"      # Auto-created if missing
MIS_MINIO_OBJECT_PREFIX = "daily-md-report"
MIS_MINIO_SECURE = False

# --- Auth & RBAC (uses your monolith's existing session auth + Groups/Permissions) ---
MIS_ENFORCE_AUTH = True
MIS_ALLOW_ANONYMOUS_READ = False
MIS_REQUIRE_VIEW_PERM = False   # Set True to also require `executive_mis.view_mis_dashboard` on GET
MIS_REQUIRE_CSRF = False        # Keep False because the unchanged React SPA posts without X-CSRFToken
```

### 3. Mount the URLs in your monolith's `urls.py`
```python
from django.urls import include, path

urlpatterns = [
    # ... existing monolith routes ...
    path("api/", include("executive_mis.urls")),
]
```
*(If your monolith already uses `/api/` for other modules, include `executive_mis.urls` inside that `/api/` URLconf or route the MIS sub-paths via IIS ARR.)*

### 4. Run Migrations and Seed Namespaced MIS Roles (Empty Real-Data Start)
```bash
python manage.py migrate executive_mis
python manage.py setup_mis_roles
```
* `setup_mis_roles` creates `MIS_*`-prefixed Django Groups (customize via `--prefix`) and **only manages `executive_mis` permissions** — it never modifies or removes your monolith's existing roles or non-MIS permissions.
* The app starts **completely empty** with zero dummy data (`GET /api/data` returns a clean empty payload until authorized employees upload real Excel files).
* *(Optional)* If you already have real Excel files in a server folder to import once, run:
  ```bash
  python manage.py import_input_folder --input-dir /path/to/real/Input
  ```

### 5. IIS + ARR (`web.config`) Setup
See `backend/web.config.example`:
- Set `<requestLimits maxAllowedContentLength="31457280" />` (30 MB) so IIS doesn't block larger `Mb51.xlsx` / `Production Plan.xlsx` uploads.
- Proxy `^api/(.*)` via ARR to your Django monolith process. MinIO `:9000` can stay bound to `127.0.0.1` because Django streams all authorized uploads/downloads directly.

---

## Per-File Django Permissions Reference

All permissions live under content type `executive_mis | MIS Input / Generated Excel File`:

| Permission Codename | What It Allows Uploading / Doing |Target Subfolder in UI |
|---|---|---|
| `upload_crm` | `CRM.xlsx` | `/Input (Root)` |
| `upload_prod_plan` | `Production Plan.xlsx` | `/Input (Root)` |
| `upload_demand` | `Demand.xlsx` | `/Input (Root)` |
| `upload_calendar` | `Calendar.xlsx` | `/Input (Root)` |
| `upload_exchange` | `Exchange Rate.xlsx` | `/Input (Root)` |
| `upload_master` | `Master.xlsx` | `/Input (Root)` |
| `upload_mb51` | `Mb51.xlsx` / `MB51.xlsx` | `/Input (Root)` |
| `upload_mb52` | `MB52.xlsx` | `/Input (Root)` |
| `upload_price` | `Price.xlsx` | `/Input (Root)` |
| `upload_rmpm` | `Critical_RMPM_Input.xlsx` | `/Input (Root)` |
| `upload_deviation_log` | `Executive_4M_Deviation_Log.xlsx` | `/Input (Root)` |
| `upload_manpower_req` | `Manpower Requirement.xlsx` | `/Input/Manpower Data` |
| `upload_manpower_mf1` | MF1 Attendance workbooks | `/Input/Manpower Data/MF1` |
| `upload_manpower_mf2` | MF2 Attendance workbooks | `/Input/Manpower Data/MF2` |
| `upload_manpower_mf3` | MF3 Attendance workbooks | `/Input/Manpower Data/MF3` |
| `upload_manpower_machining` | Machining Attendance workbooks | `/Input/Manpower Data/Machining` |
| `upload_all_mis_files` | Master shortcut to upload **any** file slot | All folders |
| `manage_4m_deviations` | Add / edit / delete 4M Deviations | Action |
| `manage_callouts` | Add / delete Dashboard Callout Notes | Action |
| `manage_manpower_actions` | Edit HR Status & Supervisor Action | Action |
| `run_crm_rollover` | Trigger CRM Rollover rebuild | Action |
| `view_mis_dashboard` | View dashboard (when `MIS_REQUIRE_VIEW_PERM=True`) | Read |

### Pre-configured Django Groups (`python manage.py setup_mis_roles`)
- `MIS_Admin` — Full upload & edit access
- `MIS_Executive_Viewer` — View dashboard + add executive callout notes
- `MIS_PPC_Planner` — `CRM.xlsx`, `Production Plan.xlsx`, `Demand.xlsx`, `Calendar.xlsx`, CRM Rollover, 4M Register
- `MIS_SAP_Inventory_Uploader` — `Mb51.xlsx`, `MB52.xlsx`, `Master.xlsx`, CRM Rollover
- `MIS_SCM_RMPM_Uploader` — `Critical_RMPM_Input.xlsx`, `Mb51.xlsx`, `MB52.xlsx`, 4M Register
- `MIS_Finance_Uploader` — `Price.xlsx`, `Exchange Rate.xlsx`
- `MIS_HR_Manpower_Admin` — `Manpower Requirement.xlsx` + all 4 unit attendance folders + HR actions
- `MIS_MF1_Supervisor`, `MIS_MF2_Supervisor`, `MIS_MF3_Supervisor`, `MIS_Machining_Supervisor` — Unit's own attendance folder + HR actions + 4M Register

*(In Django Admin, you can edit any Group's permissions, create custom Groups, or assign extra file permissions directly on any User.)*

---

## Running Standalone Locally for Testing
```bash
cd backend
cp .env.example .env
# For quick local test without local Postgres/MinIO running:
# Set POSTGRES_DB= (empty) and MIS_STORAGE_BACKEND=local and MIS_ENFORCE_AUTH=False in .env
.venv/bin/python manage.py migrate
.venv/bin/python manage.py setup_mis_roles
.venv/bin/python manage.py import_input_folder
.venv/bin/python manage.py test executive_mis
.venv/bin/python manage.py runserver 0.0.0.0:8006
```
