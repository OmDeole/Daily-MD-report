"""
Standalone Django settings for running/testing `executive_mis` independently.
When merging into your monolith, copy the `executive_mis` folder and the `MIS_*`
settings block at the bottom of this file into your monolith's `settings.py`.
"""
from __future__ import annotations

import os
from pathlib import Path

try:
    from dotenv import load_dotenv
    load_dotenv(Path(__file__).resolve().parent.parent / ".env")
except ImportError:
    pass

BASE_DIR = Path(__file__).resolve().parent.parent
PROJECT_ROOT = BASE_DIR.parent  # Points to Daily-MD-report root (contains dist/ and Input/)


def _env_bool(name: str, default: bool = False) -> bool:
    val = os.environ.get(name)
    if val is None:
        return default
    return val.strip().lower() in ("1", "true", "yes", "on")


SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY", "dev-insecure-daily-md-report-secret-key")
DEBUG = _env_bool("DJANGO_DEBUG", True)
ALLOWED_HOSTS = [
    h.strip()
    for h in os.environ.get("DJANGO_ALLOWED_HOSTS", "localhost,127.0.0.1,0.0.0.0,*").split(",")
    if h.strip()
]

INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    # Drop-in MIS backend app:
    "executive_mis",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "config.urls"

FRONTEND_DIST_DIR = PROJECT_ROOT / "dist"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [FRONTEND_DIST_DIR] if FRONTEND_DIST_DIR.exists() else [],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
            ],
        },
    },
]

WSGI_APPLICATION = "config.wsgi.application"
ASGI_APPLICATION = "config.asgi.application"

# ---------------------------------------------------------------------------
# Database: PostgreSQL in production/monolith; optional SQLite fallback for
# offline local smoke-tests when POSTGRES_DB is not configured.
# ---------------------------------------------------------------------------
POSTGRES_DB = os.environ.get("POSTGRES_DB", "").strip()
if POSTGRES_DB:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.postgresql",
            "NAME": POSTGRES_DB,
            "USER": os.environ.get("POSTGRES_USER", "postgres"),
            "PASSWORD": os.environ.get("POSTGRES_PASSWORD", "postgres"),
            "HOST": os.environ.get("POSTGRES_HOST", "127.0.0.1"),
            "PORT": os.environ.get("POSTGRES_PORT", "5432"),
            "CONN_MAX_AGE": int(os.environ.get("POSTGRES_CONN_MAX_AGE", "60")),
        }
    }
else:
    DATABASES = {
        "default": {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "local_dev.sqlite3",
        }
    }

AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator"},
]

LANGUAGE_CODE = "en-us"
TIME_ZONE = os.environ.get("DJANGO_TIME_ZONE", "Asia/Kolkata")
USE_I18N = True
USE_TZ = True

STATIC_URL = "/static/"
STATIC_ROOT = BASE_DIR / "staticfiles"

# Reverse-proxy headers for IIS ARR (Application Request Routing)
USE_X_FORWARDED_HOST = True
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")

# Allow full-folder uploads (up to 300 files / 120 MB payload, 30 MB per file)
DATA_UPLOAD_MAX_NUMBER_FILES = 300
DATA_UPLOAD_MAX_MEMORY_SIZE = 120 * 1024 * 1024
FILE_UPLOAD_MAX_MEMORY_SIZE = 30 * 1024 * 1024

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ===========================================================================
# EXECUTIVE MIS APP SETTINGS (Copy this block into your monolith settings.py)
# ===========================================================================
# Storage backend: "minio" (uses boto3 against MinIO :9000) or "local"
MIS_STORAGE_BACKEND = os.environ.get("MIS_STORAGE_BACKEND", "minio")
MIS_MINIO_ENDPOINT_URL = os.environ.get("MIS_MINIO_ENDPOINT_URL", "http://127.0.0.1:9000")
MIS_MINIO_ACCESS_KEY = os.environ.get("MIS_MINIO_ACCESS_KEY", "minioadmin")
MIS_MINIO_SECRET_KEY = os.environ.get("MIS_MINIO_SECRET_KEY", "minioadmin")
MIS_MINIO_BUCKET_NAME = os.environ.get("MIS_MINIO_BUCKET_NAME", "executive-mis")
MIS_MINIO_REGION = os.environ.get("MIS_MINIO_REGION", "us-east-1")
MIS_MINIO_SECURE = _env_bool("MIS_MINIO_SECURE", False)
MIS_MINIO_OBJECT_PREFIX = os.environ.get("MIS_MINIO_OBJECT_PREFIX", "daily-md-report")

# Fallback directory when MIS_STORAGE_BACKEND="local"
MIS_LOCAL_STORAGE_DIR = Path(
    os.environ.get("MIS_LOCAL_STORAGE_DIR", str(BASE_DIR / "local_minio_fallback"))
)

# Initial local Input folder for one-time bootstrap (`manage.py import_input_folder`)
MIS_INITIAL_INPUT_DIR = Path(
    os.environ.get("MIS_INITIAL_INPUT_DIR", str(PROJECT_ROOT / "Input"))
)

# Auth & Django Groups/Permissions enforcement
# Default False for standalone deployment (anyone can view & upload);
# set MIS_ENFORCE_AUTH=True when merged into the authenticated monolith.
MIS_ENFORCE_AUTH = _env_bool("MIS_ENFORCE_AUTH", False)
MIS_ALLOW_ANONYMOUS_READ = _env_bool("MIS_ALLOW_ANONYMOUS_READ", True)
MIS_REQUIRE_CSRF = _env_bool("MIS_REQUIRE_CSRF", False)

# Default reference date fallback when MB51 has no dates yet (empty = no dummy date)
MIS_DEFAULT_REF_DATE = os.environ.get("MIS_DEFAULT_REF_DATE", "")
