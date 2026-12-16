# Implementation Tasks — Upstream `48d83ce` (Auth, Planner, Shift Entry & Workflow) in Django Backend

Target app: `backend/executive_mis/` (PostgreSQL + MinIO `:9000` + Django Auth/Groups, monolith-ready).

---

## Phase 1 — PostgreSQL Models & Migrations (`backend/executive_mis/models.py`)
- [x] **1.1 Add `MisUserScope` model (`OneToOneField(AUTH_USER_MODEL)`):**
  - Fields: `role` (`TEAM_LEADER`, `SHIFT_SUPERVISOR`, `PRODUCTION_PLANNER`, `PRODUCTION_COORDINATOR`, `MF_MANAGER`, `PLANT_HEAD`, `OPERATION_HEAD`), `assigned_mf` (`ALL`, `MF1`, `MF2`, `MF3`, `Machining`), `assigned_shift` (`ALL`, `A`, `B`, `C`), `updated_at`.
  - Add helper `get_user_scope(user)` and `to_safe_user(user, session_shift="ALL")` matching the frontend `SafeUser` JSON shape (`user_id`, `username`, `full_name`, `role`, `role_label`, `assigned_mf`, `assigned_shift`, `is_active`).
- [x] **1.2 Add `DailyPlanEntry` model (per `period_ym`):**
  - Fields: `period_ym`, `plan_key` (`date::mf::part`), `date`, `mf`, `line`, `part`, `name`, `shift_a`, `shift_b`, `shift_c`, `total_qty`, `source` (`MANUAL` / `EXCEL`), `updated_by`, `updated_at`.
  - Unique constraint on `(period_ym, plan_key)`.
- [x] **1.3 Add `ShiftActualEntry` model (per `period_ym`):**
  - Fields: `period_ym`, `entry_key` (`date::mf::shift::part`), `date`, `mf`, `line`, `part`, `name`, `shift` (`A`/`B`/`C`), `plan_qty`, `actual_qty`, `scrap_qty`, `downtime_mins`, `team_leader`, `remarks`, `workflow_status` (`PENDING_SUPERVISOR` default), `submitted_by`, `is_unplanned`, `created_on_date`, plus reviewer/approver fields (`supervisor_*`, `coordinator_*`, `mf_manager_*`, `plant_head_*`, `op_head_*`).
  - Unique constraint on `(period_ym, entry_key)`.
- [x] **1.4 Add `WorkflowAuditLog` model (per `period_ym`):**
  - Fields: `period_ym`, `item_type` (`SHIFT_ACTUAL` / `DEVIATION_4M`), `item_key`, `entry_date`, `mf`, `shift`, `part`, `from_status`, `to_status`, `action`, `actor_username`, `actor_name`, `actor_role`, `remark`, `created_at`.
- [x] **1.5 Extend `Deviation4M` model:**
  - Add workflow tracking fields (`workflow_status`, `coordinator_*`, `mf_manager_*`, `plant_head_*`, `op_head_*`) so `DEVIATION_4M` items support the same approval/escalation chain.
- [x] **1.6 Generate & apply migration:**
  - Run `python manage.py makemigrations executive_mis` and `python manage.py migrate`.

---

## Phase 2 — Auth, Session & User Directory APIs (`permissions.py`, `views.py`, `urls.py`)
- [x] **2.1 Implement Django session-backed auth helpers:**
  - Store `session_shift` (`ALL`/`A`/`B`/`C`) in `request.session["mis_session_shift"]` for `TEAM_LEADER` & `SHIFT_SUPERVISOR` logins (`role_requires_login_shift`).
  - Support both `MIS_ENFORCE_AUTH=False` (open/standalone mode) and `MIS_ENFORCE_AUTH=True` (monolith/password mode).
- [x] **2.2 Auth & User API endpoints:**
  - `GET /api/auth/status` — returns bootstrap status (`initialized`, `password_required`, and dropdown users when password-free mode is active).
  - `POST /api/auth/bootstrap` — first-run Operation Head creation (+ optional `seed_plant_roles`).
  - `POST /api/auth/login` — authenticates via Django `authenticate()` + `login()`, validates required shift for `TEAM_LEADER`/`SHIFT_SUPERVISOR`.
  - `GET /api/auth/me` — returns current `SafeUser` + active `session_shift`.
  - `POST /api/auth/logout` — calls Django `logout()`.
  - `GET /api/users`, `POST /api/users/create`, `POST /api/users/update` — restricted to `OPERATION_HEAD`, `PLANT_HEAD`, or `is_superuser`.
- [x] **2.3 Update `setup_mis_roles` management command:**
  - Create/update Django `Group`s for all 7 plant roles (`MIS_Operation_Head`, `MIS_Plant_Head`, `MIS_Production_Planner`, `MIS_Production_Coordinator`, `MIS_MF_Manager`, `MIS_Shift_Supervisor`, `MIS_Team_Leader`) + file upload permissions without removing any non-MIS monolith permissions.

---

## Phase 3 — Engine, Shift Reconciliation & Role Scoping (`engine.py`, `services.py`)
- [x] **3.1 Upgrade `read_all_production_plan_sheets` in `engine.py`:**
  - Extract `shift_a`, `shift_b`, `shift_c`, and `plan_qty` (falling back to 38%/35%/27% split when only `Total` exists).
- [x] **3.2 Merge `Production Plan.xlsx` + `DailyPlanEntry` in `services.py`:**
  - Load `EXCEL` rows from `ParsedWorkbookData` + `MANUAL` overrides from `DailyPlanEntry`.
  - On planner saves/deletes, sync merged rows back to `Production Plan.xlsx` in MinIO + `ParsedWorkbookData` and recompute CRM rollover & `DashboardSnapshot`.
- [x] **3.3 Compute SAP vs. Team Leader reconciliation in `build_strict_data()`:**
  - Compute `daily_reconciliation` (`sap_mb51_q`, `tl_day_q`, `sap_vs_tl_delta`, `effective_act_q`, `actual_source` = `SAP_MB51` / `TL_PENDING_SAP` / `NONE`).
  - Attach `daily_act` per product and expose `planner_rows`, `team_leader_actuals`, and `workflow_audit_log` in the `/api/data` payload.
- [x] **3.4 Implement `build_scoped_data_for_user(payload, scope)`:**
  - `TEAM_LEADER`: strictly assigned MF + session Shift.
  - `SHIFT_SUPERVISOR`: strictly assigned MF + session Shift (`team_leader_actuals`, `deviations`, `workflow_audit_log`).
  - `PRODUCTION_PLANNER`: Planner + CRM Rollover across MFs.
  - `PRODUCTION_COORDINATOR`: assigned MF (Plan vs Actual, Planner, Workflow).
  - `MF_MANAGER`: assigned MF (4M, Plan vs Actual, Daily Update, Manpower).
  - `PLANT_HEAD` / `OPERATION_HEAD` (or `MIS_ENFORCE_AUTH=False`): full plant-wide payload.

---

## Phase 4 — Planner, Team Leader & Workflow Endpoints (`views.py`, `urls.py`)
- [x] **4.1 Production Planner endpoints:**
  - `POST /api/planner/save` — validate & upsert `DailyPlanEntry` rows (MF-scoped for Coordinator/MF Manager; all MFs for Planner/Heads), sync to MinIO workbook, recompute snapshot.
  - `POST /api/planner/delete` — delete single `DailyPlanEntry` row (`date`, `mf`, `part`), sync & recompute.
  - `POST /api/planner/upload` — upload `Production Plan.xlsx` into MinIO, import rows into `DailyPlanEntry`, recompute CRM & snapshot.
- [x] **4.2 Team Leader Shift Entry endpoint:**
  - `POST /api/team_leader/save` — block `SHIFT_SUPERVISOR` (verify-only, `403`), enforce `TEAM_LEADER` MF + session Shift ownership, enforce same-day lock (`server_today`) and lock already-verified/approved statuses (`PENDING_SUPERVISOR` / `RETURNED_TO_TL` / `REJECTED_BY_COORDINATOR` only), write `WorkflowAuditLog`.
- [x] **4.3 Approval & Escalation Workflow endpoints:**
  - `POST /api/workflow/action` & `POST /api/workflow/bulk-action` implementing transitions for both `SHIFT_ACTUAL` and `DEVIATION_4M`:
    - `SHIFT_SUPERVISOR`: `VERIFY` -> `PENDING_COORDINATOR` | `RETURN` -> `RETURNED_TO_TL`
    - `PRODUCTION_COORDINATOR`: `ACCEPT` -> `PENDING_MF_MANAGER` | `REJECT` -> `REJECTED_BY_COORDINATOR`
    - `MF_MANAGER`: `APPROVE_ESCALATE` -> `PENDING_PLANT_HEAD` (+ optional 4M updates) | `RETURN` -> `PENDING_COORDINATOR`
    - `PLANT_HEAD`: `APPROVE_TO_OP_HEAD` -> `PENDING_OPERATION_HEAD` | `FINAL_APPROVE` -> `APPROVED_OPERATION_HEAD` | `RETURN` -> `PENDING_MF_MANAGER`
    - `OPERATION_HEAD`: `FINAL_APPROVE` -> `APPROVED_OPERATION_HEAD` | `RETURN` -> `PENDING_PLANT_HEAD`
  - Record every transition in `WorkflowAuditLog` and return scoped payload.

---

## Phase 5 — Frontend Sync, Admin & Verification
- [x] **5.1 Sync updated frontend (`src/` & `index.html`) from `upstream/main` (`48d83ce`):**
  - Pull in sign-in overlay, `Users & Roles`, `Production Planner`, `Shift Production Entry`, `Approval & Escalation Hub`, and `Missing Price Exception` tabs + Google Fonts & CSS.
  - Keep our SQLite/internal-path UI text removals intact (no `SQLite` or `/Input/Periods/...` shown to end users).
  - Run `npm run lint` and `npm run build` -> `dist/`.
- [x] **5.2 Register new models in `admin.py`:**
  - Register `MisUserScope`, `DailyPlanEntry`, `ShiftActualEntry`, `WorkflowAuditLog` with period/MF/status filters.
- [x] **5.3 Expand `tests.py` & verify:**
  - Test `/api/auth/bootstrap`, `/api/auth/login` (shift requirement), `/api/users/create` & `update`.
  - Test `/api/planner/save`, `/api/planner/delete`, `/api/planner/upload`.
  - Test `/api/team_leader/save` (MF/shift scoping, `SHIFT_SUPERVISOR` 403, past-day lock, locked-status skip).
  - Test `/api/workflow/action` & `/api/workflow/bulk-action` across the full approval chain + `WorkflowAuditLog`.
  - Test `GET /api/data` role scoping per role + standalone open mode (`MIS_ENFORCE_AUTH=False`).
  - Run `backend/.venv/bin/python backend/manage.py test executive_mis` and confirm all tests pass.
