"""Production Django 5.x settings for CLWC IPHCA.

Designed for Render Free Web Service (512 MB RAM, region: frankfurt) + Neon Free PostgreSQL
(pooled DATABASE_URL at runtime, unpooled DIRECT_URL for migrations, and automatic
SQLite fallback locally when DATABASE_URL is not configured).
"""

from __future__ import annotations

import hashlib
import hmac
import os
import secrets
import sys
from pathlib import Path

import dj_database_url
from django.core.exceptions import ImproperlyConfigured
from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent.parent
load_dotenv(BASE_DIR / ".env")


def env_bool(name: str, default: bool = False, environ: dict[str, str] | None = None) -> bool:
    env = environ if environ is not None else os.environ
    raw = env.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def parse_csv_env(name: str, default: str = "", fallback_name: str = "", environ: dict[str, str] | None = None) -> list[str]:
    env = environ if environ is not None else os.environ
    raw = env.get(name)
    if raw is None and fallback_name:
        raw = env.get(fallback_name)
    if raw is None:
        raw = default
    return [item.strip() for item in raw.split(",") if item.strip()]


def resolve_runtime_security(environ: dict[str, str] | None = None) -> dict:
    """Resolve DEBUG, SECRET_KEY, hosts/origins, and HTTPS cookie/redirect flags cleanly for Render vs local dev."""
    env = environ if environ is not None else os.environ
    is_render = env_bool("RENDER", default=False, environ=env)

    raw_debug = env.get("DEBUG")
    if raw_debug is None:
        raw_debug = env.get("DJANGO_DEBUG")
    if raw_debug is None:
        # Local development without RENDER=true defaults to DEBUG=True; Render defaults to DEBUG=False
        debug = not is_render
    else:
        debug = raw_debug.strip().lower() in {"1", "true", "yes", "on"}

    raw_secret = (env.get("SECRET_KEY") or env.get("DJANGO_SECRET_KEY") or "").strip()
    if raw_secret:
        if len(raw_secret) >= 50 and not raw_secret.startswith("django-insecure-"):
            secret_key = raw_secret
        else:
            # Deterministically expand shorter secrets (such as Render's 44-char generateValue secret)
            # into a 128-character HMAC-SHA512 signing key shared identically across Gunicorn workers.
            secret_key = hmac.new(
                b"clwc-iphca-render-secret-key-derivation",
                raw_secret.encode("utf-8"),
                hashlib.sha512,
            ).hexdigest()
    elif is_render and not debug:
        raise ImproperlyConfigured("SECRET_KEY environment variable is required when running on Render.")
    else:
        secret_key = secrets.token_urlsafe(64)

    default_hosts = (
        "clwc.onrender.com,.onrender.com"
        if is_render
        else "localhost,127.0.0.1,[::1],clwc.onrender.com,.onrender.com"
    )
    allowed_hosts = parse_csv_env(
        "ALLOWED_HOSTS",
        default=default_hosts,
        fallback_name="DJANGO_ALLOWED_HOSTS",
        environ=env,
    )

    default_origins = (
        "https://*.onrender.com"
        if is_render
        else "http://localhost:8000,http://127.0.0.1:8000,https://*.onrender.com"
    )
    csrf_trusted_origins = parse_csv_env(
        "CSRF_TRUSTED_ORIGINS",
        default=default_origins,
        environ=env,
    )

    render_hostname = env.get("RENDER_EXTERNAL_HOSTNAME", "").strip()
    if render_hostname:
        if render_hostname not in allowed_hosts:
            allowed_hosts.append(render_hostname)
        https_origin = f"https://{render_hostname}"
        if https_origin not in csrf_trusted_origins:
            csrf_trusted_origins.append(https_origin)

    secure_default = not debug
    return {
        "IS_RENDER": is_render,
        "DEBUG": debug,
        "SECRET_KEY": secret_key,
        "ALLOWED_HOSTS": allowed_hosts,
        "CSRF_TRUSTED_ORIGINS": csrf_trusted_origins,
        "SECURE_SSL_REDIRECT": env_bool("SECURE_SSL_REDIRECT", default=secure_default, environ=env),
        "SESSION_COOKIE_SECURE": env_bool("SESSION_COOKIE_SECURE", default=secure_default, environ=env),
        "CSRF_COOKIE_SECURE": env_bool("CSRF_COOKIE_SECURE", default=secure_default, environ=env),
        "SECURE_HSTS_SECONDS": 31536000 if not debug else 0,
        "SECURE_HSTS_INCLUDE_SUBDOMAINS": not debug,
        "SECURE_HSTS_PRELOAD": not debug,
    }


_SECURITY = resolve_runtime_security()
IS_RENDER = _SECURITY["IS_RENDER"]
DEBUG = _SECURITY["DEBUG"]
SECRET_KEY = _SECURITY["SECRET_KEY"]
ALLOWED_HOSTS = _SECURITY["ALLOWED_HOSTS"]
CSRF_TRUSTED_ORIGINS = _SECURITY["CSRF_TRUSTED_ORIGINS"]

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
        ssl_require=not selected_url.startswith("sqlite")
        and "localhost" not in selected_url
        and "127.0.0.1" not in selected_url,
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
SECURE_SSL_REDIRECT = _SECURITY["SECURE_SSL_REDIRECT"]
SESSION_COOKIE_SECURE = _SECURITY["SESSION_COOKIE_SECURE"]
CSRF_COOKIE_SECURE = _SECURITY["CSRF_COOKIE_SECURE"]
SESSION_COOKIE_HTTPONLY = True
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_SAMESITE = "Lax"
CSRF_COOKIE_SAMESITE = "Lax"
SECURE_HSTS_SECONDS = _SECURITY["SECURE_HSTS_SECONDS"]
SECURE_HSTS_INCLUDE_SUBDOMAINS = _SECURITY["SECURE_HSTS_INCLUDE_SUBDOMAINS"]
SECURE_HSTS_PRELOAD = _SECURITY["SECURE_HSTS_PRELOAD"]
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = "DENY"
SECURE_REFERRER_POLICY = "strict-origin-when-cross-origin"
