"""Production Django 5.x settings for CLWC IPHCA.

Designed for Render Free Web Service (512 MB RAM) + Neon Free PostgreSQL
(pooled DATABASE_URL at runtime, unpooled DIRECT_URL for migrations, and
automatic SQLite fallback locally when DATABASE_URL is not configured).
"""

from __future__ import annotations

import os
import secrets
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False) -> bool:
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


# Secure by default: DEBUG is False unless DJANGO_DEBUG=True is explicitly set
DEBUG = env_bool("DJANGO_DEBUG", default=False)
IS_RENDER = env_bool("RENDER", default=False)

_env_secret = os.environ.get("DJANGO_SECRET_KEY", "").strip()
if _env_secret:
    SECRET_KEY = _env_secret
elif IS_RENDER and not DEBUG:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY environment variable is required on Render.")
else:
    # High-entropy 86-character ephemeral key for local CLI / test / check runs
    SECRET_KEY = secrets.token_urlsafe(64)

ALLOWED_HOSTS = [
    host.strip()
    for host in os.environ.get(
        "DJANGO_ALLOWED_HOSTS",
        "localhost,127.0.0.1,[::1],testserver,.onrender.com",
    ).split(",")
    if host.strip()
]

CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get(
        "CSRF_TRUSTED_ORIGINS",
        "https://*.onrender.com",
    ).split(",")
    if origin.strip()
]

render_hostname = os.environ.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
if render_hostname:
    if render_hostname not in ALLOWED_HOSTS:
        ALLOWED_HOSTS.append(render_hostname)
    https_origin = f"https://{render_hostname}"
    if https_origin not in CSRF_TRUSTED_ORIGINS:
        CSRF_TRUSTED_ORIGINS.append(https_origin)

# ---------------------------------------------------------------------------
# Applications & Middleware
# ---------------------------------------------------------------------------
INSTALLED_APPS = [
    "django.contrib.admin",
    "django.contrib.auth",
    "django.contrib.contenttypes",
    "django.contrib.sessions",
    "django.contrib.messages",
    "django.contrib.staticfiles",
    "django.contrib.humanize",
    "apps.core",
    "apps.welfare",
    "apps.sunday",
]

MIDDLEWARE = [
    "django.middleware.security.SecurityMiddleware",
    "whitenoise.middleware.WhiteNoiseMiddleware",
    "django.contrib.sessions.middleware.SessionMiddleware",
    "django.middleware.common.CommonMiddleware",
    "django.middleware.csrf.CsrfViewMiddleware",
    "django.contrib.auth.middleware.AuthenticationMiddleware",
    "django.contrib.messages.middleware.MessageMiddleware",
    "django.middleware.clickjacking.XFrameOptionsMiddleware",
]

ROOT_URLCONF = "clwc_project.urls"

TEMPLATES = [
    {
        "BACKEND": "django.template.backends.django.DjangoTemplates",
        "DIRS": [BASE_DIR / "templates"],
        "APP_DIRS": True,
        "OPTIONS": {
            "context_processors": [
                "django.template.context_processors.debug",
                "django.template.context_processors.request",
                "django.contrib.auth.context_processors.auth",
                "django.contrib.messages.context_processors.messages",
                "apps.core.context_processors.church_navigation_context",
            ],
        },
    },
]

WSGI_APPLICATION = "clwc_project.wsgi.application"
ASGI_APPLICATION = "clwc_project.asgi.application"

# ---------------------------------------------------------------------------
# Database: Neon PostgreSQL (DATABASE_URL pooled / DIRECT_URL migrations)
# with automatic local SQLite fallback when DATABASE_URL is not set.
# ---------------------------------------------------------------------------
MIGRATION_COMMANDS = {"migrate", "makemigrations", "sqlmigrate", "showmigrations", "dbshell"}


def build_database_config(
    argv: list[str] | None = None,
    environ: dict[str, str] | None = None,
) -> dict:
    args = argv if argv is not None else sys.argv
    env = environ if environ is not None else os.environ
    is_migration_cmd = len(args) > 1 and args[1] in MIGRATION_COMMANDS

    pooled_url = env.get("DATABASE_URL", "").strip()
    direct_url = (
        env.get("DIRECT_URL", "").strip()
        or env.get("DATABASE_URL_UNPOOLED", "").strip()
    )

    selected_url = (direct_url if (is_migration_cmd and direct_url) else pooled_url) or direct_url
    if not selected_url:
        return {
            "ENGINE": "django.db.backends.sqlite3",
            "NAME": BASE_DIR / "db.sqlite3",
        }

    is_pooled_pg = "-pooler" in selected_url and not selected_url.startswith("sqlite")
    cfg = dj_database_url.parse(
        selected_url,
        conn_max_age=0 if is_pooled_pg else 60,
        conn_health_checks=True,
        ssl_require=not selected_url.startswith("sqlite") and "localhost" not in selected_url and "127.0.0.1" not in selected_url,
    )
    if cfg.get("ENGINE") == "django.db.backends.postgresql" and is_pooled_pg:
        # PgBouncer transaction-pooling safe mode on Neon
        cfg["DISABLE_SERVER_SIDE_CURSORS"] = True
    return cfg


DATABASES = {
    "default": build_database_config(),
}

DEFAULT_AUTO_FIELD = "django.db.models.BigAutoField"

# ---------------------------------------------------------------------------
# Authentication & Password Validation
# ---------------------------------------------------------------------------
AUTH_PASSWORD_VALIDATORS = [
    {"NAME": "django.contrib.auth.password_validation.UserAttributeSimilarityValidator"},
    {"NAME": "django.contrib.auth.password_validation.MinimumLengthValidator", "OPTIONS": {"min_length": 10}},
    {"NAME": "django.contrib.auth.password_validation.CommonPasswordValidator"},
    {"NAME": "django.contrib.auth.password_validation.NumericPasswordValidator"},
]

LOGIN_URL = "core:login"
LOGIN_REDIRECT_URL = "core:home"
LOGOUT_REDIRECT_URL = "core:login"

# ---------------------------------------------------------------------------
# Localization (Kenya — KES / EAT)
# ---------------------------------------------------------------------------
LANGUAGE_CODE = "en-us"
TIME_ZONE = "Africa/Nairobi"
USE_I18N = True
USE_TZ = True

# ---------------------------------------------------------------------------
# Static Files (WhiteNoise CompressedManifestStaticFilesStorage)
# ---------------------------------------------------------------------------
STATIC_URL = "/static/"
STATICFILES_DIRS = [BASE_DIR / "static"]
STATIC_ROOT = BASE_DIR / "staticfiles"

STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

WHITENOISE_USE_FINDERS = DEBUG

# ---------------------------------------------------------------------------
# Security Hardening (OWASP & Django Deployment Checklist)
# ---------------------------------------------------------------------------
SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
SECURE_SSL_REDIRECT = env_bool("SECURE_SSL_REDIRECT", default=not DEBUG)
SESSION_COOKIE_SECURE = not DEBUG
CSRF_COOKIE_SECURE = not DEBUG
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_HSTS_SECONDS = 31536000 if not DEBUG else 0
SECURE_HSTS_INCLUDE_SUBDOMAINS = not DEBUG
SECURE_HSTS_PRELOAD = not DEBUG
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
