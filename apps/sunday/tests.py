"""Automated tests for Pillar B: Sunday Service Contributions & General Church Maintenance + Strict Ring-Fence Isolation."""

from __future__ import annotations

import io
from datetime import date
from decimal import Decimal

import openpyxl
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader

from apps.core.models import Member, RoleChoices, UserProfile
from apps.welfare.models import (
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareTier,
    ensure_welfare_defaults,
)
from apps.welfare.services import (
    compute_welfare_dashboard_snapshot,
    compute_welfare_eligibility_rows,
)

from .exports import (
    generate_member_tithe_statement_pdf,
    generate_sunday_maintenance_excel,
    generate_sunday_maintenance_report_pdf,
)
from .forms import TitheRecordForm
from .models import (
    ChurchMaintenanceExpense,
    SundayServiceOffering,
    TitheRecord,
)
from .services import (
    compute_member_tithe_statement,
    compute_sunday_maintenance_dashboard,
)

User = get_user_model()


class SundayAndMaintenanceRingFenceTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.men_tier = WelfareTier.objects.get(name="Men")
        self.welfare_member = Member.objects.create(
            member_id="CLWC-001",
            full_name="Duke Otieno Ouma",
            is_welfare_member=True,
            tier=self.men_tier,
            join_date=date(2026, 12, 1),
        )
        self.congregant = Member.objects.create(
            full_name="David Njuguna Karanja",
            phone_number="0721000111",
            is_welfare_member=False,
        )

    def test_tithe_record_validations_and_quick_create_congregant_zero_welfare_arrears(self):
        # M-PESA tithe requires non-empty unique transaction_ref
        bad_mpesa = TitheRecord(
            service_date=date(2026, 12, 13),
            member=self.congregant,
            payment_method="M-PESA",
            transaction_ref="",
            amount_kes=Decimal("3500.00"),
            recorded_by="Treasurer",
        )
        with self.assertRaises(ValidationError):
            bad_mpesa.full_clean()

        # Valid M-PESA tithe
        t1 = TitheRecord(
            service_date=date(2026, 12, 13),
            member=self.congregant,
            payment_method="M-PESA",
            transaction_ref="TTHMPESA001",
            amount_kes=Decimal("3500.00"),
            recorded_by="Treasurer",
        )
        t1.full_clean()
        t1.save()
        self.assertTrue(t1.receipt_no.startswith("TTH-20261213-"))

        # Duplicate ref rejected
        dup_t = TitheRecord(
            service_date=date(2026, 12, 13),
            member=self.welfare_member,
            payment_method="M-PESA",
            transaction_ref="tthmpesa001",
            amount_kes=Decimal("2000.00"),
            recorded_by="Treasurer",
        )
        with self.assertRaises(ValidationError):
            dup_t.full_clean()

        # Quick-create visitor/congregant via TitheRecordForm
        form = TitheRecordForm(
            data={
                "service_date": "2026-12-13",
                "quick_congregant_name": "Sarah Wambui Githae",
                "quick_congregant_phone": "0700999888",
                "payment_method": "Cash",
                "transaction_ref": "",
                "amount_kes": "1800.00",
                "recorded_by": "Treasurer",
            }
        )
        self.assertTrue(form.is_valid(), form.errors)
        t2 = form.save()
        self.assertFalse(t2.member.is_welfare_member)
        self.assertTrue(t2.member.member_id.startswith("CONG-"))

        # Confirm neither non-welfare congregant appears in Welfare Eligibility/Arrears
        elig_ids = {r.member_id for r in compute_welfare_eligibility_rows(as_of_date=date(2026, 12, 15))}
        self.assertEqual(elig_ids, {"CLWC-001"})

    def test_sunday_service_offering_channel_reconciliation_and_dual_counter_rules(self):
        # Mismatched Cash + M-PESA/Bank vs Total Offering is rejected
        bad_split = SundayServiceOffering(
            service_date=date(2026, 12, 13),
            service_type=SundayServiceOffering.ServiceType.FIRST_SERVICE,
            offertory_kes=Decimal("10000.00"),
            love_offering_kes=Decimal("2500.00"),
            thanksgiving_kes=Decimal("3500.00"),
            cash_amount_kes=Decimal("5000.00"),
            mpesa_bank_amount_kes=Decimal("10000.00"),  # 15,000 != 16,000
            counted_by_primary="Usher Alice",
            counted_by_secondary="Usher Bob",
        )
        with self.assertRaises(ValidationError):
            bad_split.full_clean()

        # Same person listed twice for dual-usher verification is rejected
        same_counter = SundayServiceOffering(
            service_date=date(2026, 12, 13),
            service_type=SundayServiceOffering.ServiceType.FIRST_SERVICE,
            offertory_kes=Decimal("10000.00"),
            love_offering_kes=Decimal("2500.00"),
            thanksgiving_kes=Decimal("3500.00"),
            cash_amount_kes=Decimal("6000.00"),
            mpesa_bank_amount_kes=Decimal("10000.00"),
            counted_by_primary="Usher Alice",
            counted_by_secondary="usher alice",
        )
        with self.assertRaises(ValidationError):
            same_counter.full_clean()

        # Valid reconciled Sunday service offering
        valid_svc = SundayServiceOffering(
            service_date=date(2026, 12, 13),
            service_type=SundayServiceOffering.ServiceType.FIRST_SERVICE,
            attendance_count=180,
            offertory_kes=Decimal("10000.00"),
            love_offering_kes=Decimal("2500.00"),
            thanksgiving_kes=Decimal("3500.00"),
            cash_amount_kes=Decimal("6000.00"),
            mpesa_bank_amount_kes=Decimal("10000.00"),
            counted_by_primary="Usher Alice",
            counted_by_secondary="Treasurer Wafula",
        )
        valid_svc.full_clean()
        valid_svc.save()
        self.assertEqual(valid_svc.service_code, "SUN-2026-12-13-S1")
        self.assertEqual(valid_svc.total_offering_kes, Decimal("16000.00"))

    def test_strict_ring_fence_isolation_between_welfare_pool_and_sunday_maintenance_fund(self):
        today = date(2026, 12, 15)

        # Post Pillar A (Welfare & MMF) transactions
        WelfareContribution.objects.create(
            payment_date=today,
            member=self.welfare_member,
            month_covered="2026-12",
            payment_method="M-PESA",
            transaction_ref="WLF100001",
            base_amount_kes=Decimal("250.00"),
            topup_amount_kes=Decimal("4750.00"),
            recorded_by="Treasurer",
        )
        MMFTransaction.objects.create(
            txn_date=today,
            txn_type=MMFTransaction.TxnType.DEPOSIT,
            reference="MMF-ISO-1",
            amount_kes=Decimal("3000.00"),
            approved_by="Chair",
        )
        MMFTransaction.objects.create(
            txn_date=today,
            txn_type=MMFTransaction.TxnType.INTEREST,
            reference="MMF-ISO-INT",
            amount_kes=Decimal("85.00"),
            approved_by="Treasurer",
        )
        WelfareDisbursement.objects.create(
            event_id="EVT-ISO-01",
            disbursement_date=today,
            event_type="Wedding",
            member=self.welfare_member,
            beneficiary_name="Duke Family",
            beneficiary_type="Active Member",
            fund_source="Welfare Pool",
            expense_category="Direct Family Support",
            amount_kes=Decimal("1000.00"),
            approved_by="Chair",
        )

        welfare_before = compute_welfare_dashboard_snapshot(as_of_date=today)
        sunday_empty = compute_sunday_maintenance_dashboard(as_of_date=today)

        self.assertEqual(welfare_before["net_welfare_pool_balance"], Decimal("4085.00"))
        self.assertEqual(sunday_empty["gross_sunday_income_kes"], Decimal("0.00"))
        self.assertEqual(sunday_empty["net_maintenance_balance_kes"], Decimal("0.00"))

        # Now post Pillar B (Sunday Tithes, Offerings & Maintenance Expenses)
        TitheRecord.objects.create(
            service_date=date(2026, 12, 13),
            member=self.welfare_member,
            payment_method="M-PESA",
            transaction_ref="TTH900001",
            amount_kes=Decimal("15000.00"),
            recorded_by="Treasurer",
        )
        TitheRecord.objects.create(
            service_date=date(2026, 12, 13),
            member=self.congregant,
            payment_method="Bank Transfer",
            transaction_ref="BNK900002",
            amount_kes=Decimal("10000.00"),
            recorded_by="Treasurer",
        )
        SundayServiceOffering.objects.create(
            service_date=date(2026, 12, 13),
            service_type=SundayServiceOffering.ServiceType.COMBINED_SERVICE,
            offertory_kes=Decimal("18000.00"),
            love_offering_kes=Decimal("4000.00"),
            thanksgiving_kes=Decimal("8000.00"),
            cash_amount_kes=Decimal("10000.00"),
            mpesa_bank_amount_kes=Decimal("20000.00"),
            counted_by_primary="Usher A",
            counted_by_secondary="Usher B",
        )
        ChurchMaintenanceExpense.objects.create(
            expense_date=today,
            category=ChurchMaintenanceExpense.Category.UTILITIES,
            payee_vendor="Kenya Power (KPLC)",
            description="Sanctuary December electricity token",
            payment_method="M-PESA",
            transaction_ref="KPLC778899",
            amount_kes=Decimal("6500.00"),
            approved_by="Senior Pastor",
        )
        ChurchMaintenanceExpense.objects.create(
            expense_date=today,
            category=ChurchMaintenanceExpense.Category.CLEANING_GROUNDS,
            payee_vendor="CleanSanctuary Supplies",
            description="Detergents and compound mowing",
            payment_method="Cash",
            amount_kes=Decimal("2500.00"),
            approved_by="Treasurer",
        )

        # Re-evaluate BOTH dashboards -> Welfare Pool must remain 100% untouched!
        welfare_after = compute_welfare_dashboard_snapshot(as_of_date=today)
        sunday_after = compute_sunday_maintenance_dashboard(as_of_date=today)

        self.assertEqual(welfare_after["net_welfare_pool_balance"], Decimal("4085.00"))
        self.assertEqual(welfare_after["operating_cash_float"], welfare_before["operating_cash_float"])
        self.assertEqual(welfare_after["current_mmf_balance"], welfare_before["current_mmf_balance"])

        # Verify Pillar B exact totals:
        # Tithes = 25,000 | Offertory = 18,000 | Love = 4,000 | Thanksgiving = 8,000 -> Gross = 55,000
        # Maintenance Spent = 9,000 -> Net General Maintenance Balance = 46,000
        self.assertEqual(sunday_after["total_tithes_kes"], Decimal("25000.00"))
        self.assertEqual(sunday_after["total_offertory_kes"], Decimal("18000.00"))
        self.assertEqual(sunday_after["total_love_offering_kes"], Decimal("4000.00"))
        self.assertEqual(sunday_after["total_thanksgiving_kes"], Decimal("8000.00"))
        self.assertEqual(sunday_after["gross_sunday_income_kes"], Decimal("55000.00"))
        self.assertEqual(sunday_after["total_maintenance_spent_kes"], Decimal("9000.00"))
        self.assertEqual(sunday_after["net_maintenance_balance_kes"], Decimal("46000.00"))
        # Channel split floats: Cash = 10,000 - 2,500 = 7,500 | Digital = (25,000 + 20,000) - 6,500 = 38,500 (7500+38500=46000)
        self.assertEqual(sunday_after["expected_cash_float_kes"], Decimal("7500.00"))
        self.assertEqual(sunday_after["expected_mpesa_bank_float_kes"], Decimal("38500.00"))

        # Verify Member Tithe Statement (Web service + 1-Page A4 PDF)
        t_stmt = compute_member_tithe_statement(self.congregant, year=2026)
        self.assertEqual(t_stmt["total_tithes_kes"], Decimal("10000.00"))

        tithe_pdf = generate_member_tithe_statement_pdf(self.congregant, year=2026)
        t_reader = PdfReader(io.BytesIO(tithe_pdf))
        self.assertEqual(len(t_reader.pages), 1)
        self.assertIn("David Njuguna Karanja", t_reader.pages[0].extract_text())

        # Verify 1-Page A4 Sunday & Maintenance Financial Report PDF & Excel
        rep_pdf = generate_sunday_maintenance_report_pdf(as_of_date=today)
        r_reader = PdfReader(io.BytesIO(rep_pdf))
        self.assertEqual(len(r_reader.pages), 1)
        self.assertIn("SUNDAY SERVICE CONTRIBUTIONS", r_reader.pages[0].extract_text())

        xlsx_bytes = generate_sunday_maintenance_excel(as_of_date=today)
        wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        self.assertEqual(
            wb.sheetnames,
            [
                "01_Maintenance_Summary",
                "02_Tithe_Ledger",
                "03_Sunday_Offerings",
                "04_Maintenance_Expenses",
            ],
        )
        self.assertEqual(wb["01_Maintenance_Summary"]["B9"].value, "=SUM(B5:B8)")
        self.assertEqual(wb["01_Maintenance_Summary"]["B11"].value, "=B9-B10")


class SundayLedgerPaginationHTTPTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        admin = User.objects.create_superuser(
            username="sunday_ledger_admin", email="sunday-ledger@clwc.org", password="StrongPassword!2026"
        )
        profile, _ = UserProfile.objects.get_or_create(user=admin)
        profile.role = RoleChoices.SUPER_ADMIN
        profile.save()
        profile.sync_group_membership()
        self.client.force_login(admin)
        self.member = Member.objects.create(
            full_name="Pagination Congregant",
            phone_number="0712345000",
            is_welfare_member=False,
        )
        for index in range(18):
            TitheRecord.objects.create(
                service_date=date(2026, 12, 13),
                member=self.member,
                payment_method="Cash",
                amount_kes=Decimal("100.00"),
                recorded_by="Treasurer",
            )
            SundayServiceOffering.objects.create(
                service_date=date(2026, 12, 13),
                service_type=SundayServiceOffering.ServiceType.FIRST_SERVICE,
                offertory_kes=Decimal("100.00"),
                love_offering_kes=Decimal("0.00"),
                thanksgiving_kes=Decimal("0.00"),
                cash_amount_kes=Decimal("100.00"),
                mpesa_bank_amount_kes=Decimal("0.00"),
                counted_by_primary=f"Counter A {index:02d}",
                counted_by_secondary=f"Counter B {index:02d}",
            )
            ChurchMaintenanceExpense.objects.create(
                expense_date=date(2026, 12, 13),
                category=ChurchMaintenanceExpense.Category.SANCTUARY_BUILDING,
                payee_vendor=f"Pagination Vendor {index:02d}",
                description="Routine maintenance",
                payment_method="Cash",
                amount_kes=Decimal("50.00"),
                approved_by="Treasurer",
            )

    def test_sunday_ledgers_paginate_htmx_and_keep_filter_query(self):
        requests = (
            (
                "sunday:tithes",
                "?q=Pagination&method=Cash&month=2026-12&per_page=15&page=2",
                ("method=Cash", "month=2026-12", "per_page=15"),
            ),
            (
                "sunday:offerings",
                "?q=Counter&service_type=First+Service&month=2026-12&per_page=15&page=2",
                ("service_type=", "month=2026-12", "per_page=15"),
            ),
            (
                "sunday:expenses",
                "?q=Pagination+Vendor&category=Sanctuary+%26+Building+Maintenance&method=Cash&month=2026-12&per_page=15&page=2",
                ("category=", "method=Cash", "month=2026-12", "per_page=15"),
            ),
        )
        for route, query, preserved in requests:
            with self.subTest(route=route):
                url = reverse(route) + query
                partial = self.client.get(url, HTTP_HX_REQUEST="true", secure=True)
                self.assertEqual(partial.status_code, 200)
                self.assertNotContains(partial, "<!doctype html", status_code=200)
                self.assertContains(partial, "Showing 16–18 of 18")
                for value in preserved:
                    self.assertContains(partial, value)
                full_page = self.client.get(url, secure=True)
                self.assertEqual(full_page.status_code, 200)
                self.assertContains(full_page, "<!doctype html")
