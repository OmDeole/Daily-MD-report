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
    path("periods", views.api_periods, name="api_periods"),
    path("periods/create", views.api_periods_create, name="api_periods_create"),
    path("data", views.api_data, name="api_data"),
    path("save_4m", views.api_save_4m, name="api_save_4m"),
    path("delete_4m", views.api_delete_4m, name="api_delete_4m"),
    path("save_callout", views.api_save_callout, name="api_save_callout"),
    path("delete_callout", views.api_delete_callout, name="api_delete_callout"),
    path("save_manpower_action", views.api_save_manpower_action, name="api_save_manpower_action"),
    path("crm/run_rollover", views.api_crm_run_rollover, name="api_crm_run_rollover"),
    path("crm/download_xlsx", views.api_crm_download_xlsx, name="api_crm_download_xlsx"),
    path("input_files", views.api_input_files, name="api_input_files"),
    path("upload_input_files", views.api_upload_input_files, name="api_upload_input_files"),
    path("download_input_file", views.api_download_input_file, name="api_download_input_file"),
    path("me_permissions", views.api_me_permissions, name="api_me_permissions"),
]
