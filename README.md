# Christian Life Worship Centre — IPHCA (CLWC IPHCA) Treasury & Welfare Platform

Production financial stewardship web application for **Christian Life Worship Centre — IPHCA**, architected for **Render Free Web Service (512 MB RAM)** paired with **Neon Free PostgreSQL** (permanent free tier).

---

## Dual-Fund Ring-Fenced Architecture

The system strictly isolates church monies into two independent accounting pillars at both the database and business-logic levels so balances never mix:

1. **Fund A — Church Welfare & MMF Treasury (`apps.welfare`)**:
   - **100% Parity with `reference/CLWC_Welfare_Production.xlsx`**:
     - Editable Tiers (`Men` KES 250, `Ladies` KES 250, `Youth` KES 150), Governance Rules (`Probation_Months=3`, `Max_Arrears_Months=2`, `Welfare_Start_Date=2026-12-01`, `Default_Bereavement_Cap_KES=15000`, `Default_Wedding_Cap_KES=10000`), and Managed Lookup Options.
     - Member & Covered Dependants Registry with unique Member ID & Full Name enforcement, duplicate phone warnings, and Pastoral `Force Eligible` Overrides (requiring a mandatory documented reason).
     - Welfare Contributions Ledger (`RCP-XXXX`), voluntary top-up controls, unique transaction reference validation, and missing M-PESA SMS code flagging.
     - Money Market Fund (MMF) & Treasury Ledger with signed impacts and chronological running balance solvency checks.
     - Events & Disbursements Ledger with cumulative per-event `Welfare Pool` `Cap_Check` (`WITHIN CAP` / `OVER CAP`).
     - Live Eligibility & Arrears Engine, 8-KPI Executive Dashboard, **6-Point System Health Score**, Real-World Cash & MMF Statement Reconciliation, and **1-Page A4 Official Member Welfare Statement PDF** (`ReportLab`) + Excel export (`openpyxl`).

2. **Fund B — Sunday Service Contributions & General Church Maintenance (`apps.sunday`)**:
   - **Per-Person Tithe Ledger (`TitheRecord`)**: Individual receipts (`TTH-YYYYMMDD-XXX`) for both Welfare Members and General Church Congregants/Visitors (with inline quick-create congregant that accrues zero welfare arrears), unique non-empty M-PESA/Bank reference enforcement, and **1-Page A4 Member Tithe Statement PDF** filterable by year or date range.
   - **Per-Sunday Bulk Service Offerings (`SundayServiceOffering`)**: Aggregate Sunday collections (`SUN-YYYY-MM-DD-S1`) itemizing Sunday Offertory, Love Offerings, and Thanksgiving, enforcing `Cash + M-PESA/Bank == Total Offering` channel reconciliation and dual-usher counter verification.
   - **General Church Maintenance & Operations Expenditure (`ChurchMaintenanceExpense`)**: Payment vouchers (`MNT-YYYYMMDD-XXX`) across 10 sanctuary & operational categories.
   - **Sunday & General Maintenance Dashboard**: Live ring-fenced balances, General Cash/M-PESA/Bank float verification, and **1-Page A4 Financial Report (PDF & Excel)**.

3. **Security, RBAC & Immutable Audit Trail (`apps.core`)**:
   - Four church roles: `Super Admin`, `Treasurer`, `Secretary`, and `Pastor / Committee`.
   - Append-only immutable `AuditLog` recording every create, update, status change, override, reconciliation, and workbook import.

---

## Local Development Setup

```bash
python3.12 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt

# Compile Tailwind CSS (standalone binary via pytailwindcss — no Node.js required)
tailwindcss -i assets/tailwind.css -o static/css/app.css --minify

# Apply migrations (uses local db.sqlite3 automatically when DATABASE_URL is unset)
python manage.py migrate

# Initialize RBAC roles, default Welfare settings, and optional superuser
DJANGO_SUPERUSER_EMAIL=admin@clwc-iphca.org \
DJANGO_SUPERUSER_PASSWORD=ChangeMeInProduction!2026 \
python manage.py init_church_system

# Idempotently import preserved reference workbook
python manage.py import_welfare_excel reference/CLWC_Welfare_Production.xlsx

# Collect static files and start development server (DEBUG=True by default locally)
python manage.py collectstatic --noinput
python manage.py runserver
```

---

## Verification & Automated Tests

```bash
# Run full automated test suite
python manage.py test

# Verify production security deployment configuration
python manage.py check --deploy
```

---

## Deploying to Render Free Tier + Neon Free PostgreSQL

1. Create a free Postgres project in **Neon** and copy:
   - **Pooled connection string** (`-pooler` hostname) -> set as `DATABASE_URL` on Render.
   - **Direct connection string** (unpooled hostname) -> set as `DIRECT_URL` on Render (automatically used by `manage.py migrate` during `build.sh`).
2. Push this repository to GitHub/GitLab and connect it to **Render** as a Blueprint (`render.yaml`) or Free Web Service.
3. Set `DATABASE_URL`, `DIRECT_URL`, `DJANGO_SUPERUSER_EMAIL`, and `DJANGO_SUPERUSER_PASSWORD` in the Render dashboard environment variables.
4. Render executes `./build.sh` and starts Gunicorn (`--workers 2 --threads 2 --max-requests 1000 --timeout 60`) safely within the 512 MB RAM budget.
