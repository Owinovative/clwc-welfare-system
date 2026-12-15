"""Idempotent Excel importer for `reference/CLWC_Welfare_Production.xlsx`."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path

import openpyxl
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.utils import timezone

from apps.core.audit import record_audit_log
from apps.core.models import AuditLog, Dependant, Member
from apps.welfare.models import (
    PROTECTED_LOOKUP_VALUES,
    LookupOption,
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareTier,
    ensure_welfare_defaults,
)


def _as_str(val) -> str:
    if val is None:
        return ""
    if isinstance(val, str) and val.startswith("="):
        return ""
    return str(val).strip()


def _as_decimal(val, default: Decimal = Decimal("0.00")) -> Decimal:
    if val in (None, ""):
        return default
    if isinstance(val, str) and val.startswith("="):
        return default
    try:
        cleaned = str(val).replace("KES", "").replace(",", "").strip()
        return Decimal(cleaned).quantize(Decimal("0.01"))
    except (InvalidOperation, ValueError):
        return default


def _as_date(val, fallback: date | None = None) -> date:
    if isinstance(val, datetime):
        return val.date()
    if isinstance(val, date):
        return val
    s = _as_str(val)
    if s:
        for fmt in ("%Y-%m-%d", "%d/%m/%Y", "%Y/%m/%d"):
            try:
                return datetime.strptime(s[:10], fmt).date()
            except ValueError:
                continue
    return fallback or timezone.localdate()


class Command(BaseCommand):
    help = "Idempotently import Welfare Settings, Members, Dependants, Contributions, MMF & Disbursements from CLWC_Welfare_Production.xlsx."

    def add_arguments(self, parser) -> None:
        parser.add_argument(
            "excel_path",
            nargs="?",
            default="reference/CLWC_Welfare_Production.xlsx",
            help="Path to CLWC_Welfare_Production.xlsx (default: reference/CLWC_Welfare_Production.xlsx)",
        )

    @transaction.atomic
    def handle(self, *args, **options) -> None:
        path = Path(options["excel_path"]).expanduser()
        if not path.exists():
            raise CommandError(f"Workbook not found at {path}")

        wb = openpyxl.load_workbook(path, data_only=True)
        cfg = ensure_welfare_defaults()
        counts = {
            "tiers": 0,
            "lookups": 0,
            "members": 0,
            "dependants": 0,
            "contributions": 0,
            "mmf": 0,
            "disbursements": 0,
        }

        # 1. 01_Settings (Table A D10:G12, Table B D16:F21, Table C I9:L14, I16:L21, N9:N15)
        if "01_Settings" in wb.sheetnames:
            ws = wb["01_Settings"]
            for idx, r in enumerate(range(10, 13), start=1):
                t_name = _as_str(ws.cell(r, 4).value)
                if not t_name:
                    continue
                rate = _as_decimal(ws.cell(r, 5).value)
                rep = _as_str(ws.cell(r, 6).value)
                notes = _as_str(ws.cell(r, 7).value)
                WelfareTier.objects.update_or_create(
                    name=t_name,
                    defaults={
                        "monthly_rate_kes": rate,
                        "group_rep": rep,
                        "notes": notes,
                        "sort_order": idx,
                    },
                )
                counts["tiers"] += 1

            rule_map: dict[str, object] = {}
            for r in range(16, 22):
                r_key = _as_str(ws.cell(r, 4).value)
                r_val = ws.cell(r, 5).value
                if r_key:
                    rule_map[r_key] = r_val

            if "Probation_Months" in rule_map and rule_map["Probation_Months"] is not None:
                cfg.probation_months = int(rule_map["Probation_Months"])
            if "Max_Arrears_Months" in rule_map and rule_map["Max_Arrears_Months"] is not None:
                cfg.max_arrears_months = int(rule_map["Max_Arrears_Months"])
            if "Min_Voluntary_TopUp_Allowed" in rule_map:
                raw_top = _as_str(rule_map["Min_Voluntary_TopUp_Allowed"]).lower()
                cfg.min_voluntary_topup_allowed = raw_top in {"yes", "true", "1"}
            if "Welfare_Start_Date" in rule_map and rule_map["Welfare_Start_Date"]:
                cfg.welfare_start_date = _as_date(rule_map["Welfare_Start_Date"], cfg.welfare_start_date)
            if "Default_Bereavement_Cap_KES" in rule_map:
                cfg.default_bereavement_cap_kes = _as_decimal(
                    rule_map["Default_Bereavement_Cap_KES"], cfg.default_bereavement_cap_kes
                )
            if "Default_Wedding_Cap_KES" in rule_map:
                cfg.default_wedding_cap_kes = _as_decimal(
                    rule_map["Default_Wedding_Cap_KES"], cfg.default_wedding_cap_kes
                )
            cfg.save()

            sheet_lookup_coords = [
                ("payment_method", 9, 9, 5),
                ("event_type", 9, 10, 5),
                ("expense_category", 9, 11, 6),
                ("fund_source", 9, 12, 5),
                ("beneficiary_type", 16, 9, 5),
                ("relationship", 9, 14, 7),
            ]
            for cat_key, hdr_row, col_idx, max_items in sheet_lookup_coords:
                for offset in range(1, max_items + 1):
                    val = _as_str(ws.cell(hdr_row + offset, col_idx).value)
                    if not val:
                        continue
                    LookupOption.objects.update_or_create(
                        category=cat_key,
                        value=val,
                        defaults={
                            "is_active": True,
                            "is_system_default": val in PROTECTED_LOOKUP_VALUES,
                            "sort_order": offset,
                        },
                    )
                    counts["lookups"] += 1

        tiers_by_name = {t.name.lower(): t for t in WelfareTier.objects.all()}

        # 2. 02_Members (Row 10+, Col D=4 .. L=12)
        if "02_Members" in wb.sheetnames:
            ws = wb["02_Members"]
            for r in range(10, ws.max_row + 1):
                m_id = _as_str(ws.cell(r, 4).value).upper()
                f_name = _as_str(ws.cell(r, 5).value)
                if not m_id and not f_name:
                    continue
                phone = _as_str(ws.cell(r, 6).value)
                tier_str = _as_str(ws.cell(r, 7).value)
                join_dt = _as_date(ws.cell(r, 8).value, cfg.welfare_start_date)
                status = _as_str(ws.cell(r, 10).value) or Member.Status.ACTIVE
                override = _as_str(ws.cell(r, 11).value) or Member.PastoralOverride.NONE
                reason = _as_str(ws.cell(r, 12).value)

                tier_obj = tiers_by_name.get(tier_str.lower())
                if tier_obj is None and tier_str:
                    tier_obj, _ = WelfareTier.objects.get_or_create(
                        name=tier_str,
                        defaults={"monthly_rate_kes": Decimal("250.00")},
                    )
                    tiers_by_name[tier_str.lower()] = tier_obj

                Member.objects.update_or_create(
                    member_id=m_id or Member.generate_next_member_id(True),
                    defaults={
                        "full_name": " ".join(f_name.split()),
                        "phone_number": phone,
                        "is_welfare_member": True,
                        "tier": tier_obj,
                        "join_date": join_dt,
                        "status": status,
                        "pastoral_override": override,
                        "override_reason": reason,
                    },
                )
                counts["members"] += 1

        members_by_name = {m.full_name.lower(): m for m in Member.objects.all()}
        members_by_id = {m.member_id.upper(): m for m in Member.objects.all()}

        # 3. 03_Dependants (Row 10+, Col D=4 .. J=10)
        if "03_Dependants" in wb.sheetnames:
            ws = wb["03_Dependants"]
            for r in range(10, ws.max_row + 1):
                dep_id = _as_str(ws.cell(r, 4).value).upper()
                mem_name = _as_str(ws.cell(r, 5).value)
                mem_id = _as_str(ws.cell(r, 6).value).upper()
                dep_name = _as_str(ws.cell(r, 7).value)
                if not dep_name and not dep_id:
                    continue
                member = members_by_name.get(mem_name.lower()) or members_by_id.get(mem_id)
                if member is None:
                    continue
                rel = _as_str(ws.cell(r, 8).value) or "Other"
                dt_added = _as_date(ws.cell(r, 9).value, member.join_date)
                notes = _as_str(ws.cell(r, 10).value)

                Dependant.objects.update_or_create(
                    dependant_id=dep_id or Dependant.generate_next_dependant_id(),
                    defaults={
                        "member": member,
                        "dependant_name": dep_name,
                        "relationship": rel,
                        "date_added": dt_added,
                        "notes": notes,
                    },
                )
                counts["dependants"] += 1

        # 4. 04_Contributions_Ledger (Row 10+, Col D=4 .. Q=17)
        if "04_Contributions_Ledger" in wb.sheetnames:
            ws = wb["04_Contributions_Ledger"]
            for r in range(10, ws.max_row + 1):
                rcp = _as_str(ws.cell(r, 4).value).upper()
                mem_name = _as_str(ws.cell(r, 6).value)
                mem_id = _as_str(ws.cell(r, 7).value).upper()
                if not rcp and not mem_name:
                    continue
                member = members_by_name.get(mem_name.lower()) or members_by_id.get(mem_id)
                if member is None:
                    continue
                pay_dt = _as_date(ws.cell(r, 5).value)
                month_cov = _as_str(ws.cell(r, 10).value) or pay_dt.strftime("%Y-%m")
                if len(month_cov) >= 7:
                    month_cov = month_cov[:7]
                method = _as_str(ws.cell(r, 11).value) or "M-PESA"
                txn_ref = _as_str(ws.cell(r, 12).value).upper()
                base_amt = _as_decimal(ws.cell(r, 13).value)
                topup_amt = _as_decimal(ws.cell(r, 14).value)
                rec_by = _as_str(ws.cell(r, 17).value) or "Excel Import"

                if base_amt + topup_amt <= Decimal("0.00"):
                    continue

                WelfareContribution.objects.update_or_create(
                    receipt_no=rcp or WelfareContribution.generate_next_receipt_no(),
                    defaults={
                        "payment_date": pay_dt,
                        "member": member,
                        "expected_monthly_rate_kes": member.monthly_rate,
                        "month_covered": month_cov,
                        "payment_method": method,
                        "transaction_ref": txn_ref,
                        "base_amount_kes": base_amt,
                        "topup_amount_kes": topup_amt,
                        "total_paid_kes": base_amt + topup_amt,
                        "recorded_by": rec_by,
                    },
                )
                counts["contributions"] += 1

        # 5. 05_MMF_Treasury (Row 10+, Col D=4 .. K=11)
        if "05_MMF_Treasury" in wb.sheetnames:
            ws = wb["05_MMF_Treasury"]
            for r in range(10, ws.max_row + 1):
                t_type = _as_str(ws.cell(r, 5).value)
                ref = _as_str(ws.cell(r, 6).value).upper()
                amt = _as_decimal(ws.cell(r, 7).value)
                if not t_type or amt <= Decimal("0.00"):
                    continue
                t_dt = _as_date(ws.cell(r, 4).value)
                app_by = _as_str(ws.cell(r, 10).value) or "Excel Import"
                notes = _as_str(ws.cell(r, 11).value)

                MMFTransaction.objects.update_or_create(
                    txn_date=t_dt,
                    txn_type=t_type,
                    reference=ref or f"MMF-ROW-{r}",
                    defaults={
                        "amount_kes": amt,
                        "approved_by": app_by,
                        "notes": notes,
                    },
                )
                counts["mmf"] += 1

        # 6. 06_Events_Disbursements (Row 10+, Col D=4 .. P=16)
        if "06_Events_Disbursements" in wb.sheetnames:
            ws = wb["06_Events_Disbursements"]
            for r in range(10, ws.max_row + 1):
                ev_id = _as_str(ws.cell(r, 4).value).upper()
                amt = _as_decimal(ws.cell(r, 13).value)
                if not ev_id or amt <= Decimal("0.00"):
                    continue
                d_dt = _as_date(ws.cell(r, 5).value)
                ev_type = _as_str(ws.cell(r, 6).value) or "Bereavement"
                mem_name = _as_str(ws.cell(r, 7).value)
                ben_name = _as_str(ws.cell(r, 9).value) or mem_name
                ben_type = _as_str(ws.cell(r, 10).value) or "Active Member"
                fund_src = _as_str(ws.cell(r, 11).value) or "Welfare Pool"
                exp_cat = _as_str(ws.cell(r, 12).value) or "Direct Family Support"
                rcp_ref = _as_str(ws.cell(r, 14).value).upper()
                app_by = _as_str(ws.cell(r, 15).value) or "Excel Import"
                notes = _as_str(ws.cell(r, 16).value)

                member = members_by_name.get(mem_name.lower())
                non_mem = "" if member else mem_name

                WelfareDisbursement.objects.update_or_create(
                    event_id=ev_id,
                    fund_source=fund_src,
                    expense_category=exp_cat,
                    receipt_ref=rcp_ref or f"{ev_id}-R{r}",
                    defaults={
                        "disbursement_date": d_dt,
                        "event_type": ev_type,
                        "member": member,
                        "non_member_name": non_mem,
                        "beneficiary_name": ben_name,
                        "beneficiary_type": ben_type,
                        "amount_kes": amt,
                        "approved_by": app_by,
                        "notes": notes,
                    },
                )
                counts["disbursements"] += 1

        record_audit_log(
            user=None,
            action="IMPORT_EXCEL",
            model_name="WelfareWorkbookImport",
            object_id=path.name,
            object_repr=f"Imported {path}",
            fund_pillar=AuditLog.FundPillar.WELFARE,
            changes=counts,
        )

        self.stdout.write(
            self.style.SUCCESS(
                f"Imported {path.name}: {counts['tiers']} tiers, {counts['lookups']} lookups, "
                f"{counts['members']} members, {counts['dependants']} dependants, "
                f"{counts['contributions']} contributions, {counts['mmf']} MMF txns, "
                f"{counts['disbursements']} disbursements."
            )
        )
