#!/usr/bin/env bash
# Render Free Web Service build script (Zero Node.js runtime overhead)
set -o errexit

pip install -r requirements.txt

# Compile standalone Tailwind CSS via pytailwindcss
tailwindcss -i assets/tailwind.css -o static/css/app.css --minify

# Collect hashed & compressed static assets for WhiteNoise
python manage.py collectstatic --noinput

# Run migrations over unpooled Neon DIRECT_URL (or SQLite locally)
python manage.py migrate --noinput

# Idempotently initialize RBAC roles/defaults and superuser when credentials are present
if [ -n "${DJANGO_SUPERUSER_EMAIL:-}" ] && [ -n "${DJANGO_SUPERUSER_PASSWORD:-}" ]; then
  python manage.py init_church_system
fi

# Idempotently seed settings/records from preserved reference workbook if present
if [ -f "reference/CLWC_Welfare_Production.xlsx" ]; then
  python manage.py import_welfare_excel reference/CLWC_Welfare_Production.xlsx
fi
