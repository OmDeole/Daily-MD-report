"""
URL routes for `executive_mis`.

Mount in your monolith's root `urls.py` as:
    path("api/", include("executive_mis.urls")),
"""
from __future__ import annotations

from django.urls import path

from . import views

app_name = "executive_mis"

urlpatterns = [
    path("auth/status", views.api_auth_status, name="api_auth_status"),
    path("auth/bootstrap", views.api_auth_bootstrap, name="api_auth_bootstrap"),
    path("auth/login", views.api_auth_login, name="api_auth_login"),
    path("auth/me", views.api_auth_me, name="api_auth_me"),
    path("auth/logout", views.api_auth_logout, name="api_auth_logout"),
    path("users", views.api_users_list, name="api_users_list"),
    path("users/create", views.api_users_create, name="api_users_create"),
    path("users/update", views.api_users_update, name="api_users_update"),
    path("periods", views.api_periods, name="api_periods"),
    path("periods/create", views.api_periods_create, name="api_periods_create"),
    path("data", views.api_data, name="api_data"),
    path("save_4m", views.api_save_4m, name="api_save_4m"),
    path("delete_4m", views.api_delete_4m, name="api_delete_4m"),
    path("workflow/action", views.api_workflow_action, name="api_workflow_action"),
    path("workflow/bulk-action", views.api_workflow_bulk_action, name="api_workflow_bulk_action"),
    path("save_callout", views.api_save_callout, name="api_save_callout"),
    path("delete_callout", views.api_delete_callout, name="api_delete_callout"),
    path("save_manpower_action", views.api_save_manpower_action, name="api_save_manpower_action"),
    path("crm/run_rollover", views.api_crm_run_rollover, name="api_crm_run_rollover"),
    path("crm/download_xlsx", views.api_crm_download_xlsx, name="api_crm_download_xlsx"),
    path("planner/save", views.api_planner_save, name="api_planner_save"),
    path("planner/delete", views.api_planner_delete, name="api_planner_delete"),
    path("planner/upload", views.api_planner_upload, name="api_planner_upload"),
    path("team_leader/save", views.api_team_leader_save, name="api_team_leader_save"),
    path("input_files", views.api_input_files, name="api_input_files"),
    path("upload_input_files", views.api_upload_input_files, name="api_upload_input_files"),
    path("download_input_file", views.api_download_input_file, name="api_download_input_file"),
    path("me_permissions", views.api_me_permissions, name="api_me_permissions"),
]
