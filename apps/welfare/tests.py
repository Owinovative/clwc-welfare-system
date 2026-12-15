"""Automated tests for Pillar A: Church Welfare & MMF Treasury (100% Excel Parity)."""

from __future__ import annotations

import io
import tempfile
from datetime import date
from decimal import Decimal
from pathlib import Path

import openpyxl
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader

from apps.core.models import Dependant, Member, RoleChoices, UserProfile

from .exports import (
    generate_member_welfare_statement_pdf,
    generate_welfare_excel_workbook,
    generate_welfare_executive_pdf,
)
from .models import (
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareSettings,
    WelfareTier,
    ensure_welfare_defaults,
)
from .services import (
    compute_single_member_eligibility,
    compute_welfare_dashboard_snapshot,
    get_disbursements_with_cap_check,
    get_mmf_ledger_with_running_balance,
)

User = get_user_model()


class WelfareBusinessLogicParityTests(TestCase):
    def setUp(self):
        self.cfg = ensure_welfare_defaults()
        self.cfg.welfare_start_date = date(2026, 7, 1)
        self.cfg.probation_months = 3
        self.cfg.max_arrears_months = 2
        self.cfg.default_bereavement_cap_kes = Decimal("15000.00")
        self.cfg.default_wedding_cap_kes = Decimal("10000.00")
        self.cfg.save()

        self.men = WelfareTier.objects.get(name="Men")
        self.ladies = WelfareTier.objects.get(name="Ladies")
        self.youth = WelfareTier.objects.get(name="Youth")
        self.today = date(2026, 12, 15)  # 6 inclusive months since 2026-07-01

    def test_eligibility_and_arrears_all_six_states(self):
        # 1. ELIGIBLE: joined July, paid all 6 months (6 * 250 = 1500)
        m_elig = Member.objects.create(
            member_id="CLWC-001",
            full_name="Duke Otieno Ouma",
            is_welfare_member=True,
            tier=self.men,
            join_date=date(2026, 7, 2),
        )
        WelfareContribution.objects.create(
            payment_date=date(2026, 7, 5),
            member=m_elig,
            month_covered="2026-07",
            payment_method="M-PESA",
            transaction_ref="MPESA00001",
            base_amount_kes=Decimal("1500.00"),
            topup_amount_kes=Decimal("500.00"),
            recorded_by="Treasurer",
        )
        s1 = compute_single_member_eligibility(m_elig, as_of_date=self.today, settings_obj=self.cfg)
        self.assertEqual(s1.months_since_join, 6)
        self.assertEqual(s1.expected_base_kes, Decimal("1500.00"))
        self.assertEqual(s1.arrears_kes, Decimal("0.00"))
        self.assertEqual(s1.eligibility_status, "ELIGIBLE")

        # 2. PROBATION: joined Nov 2026 -> 2 months (< 3 probation months)
        m_prob = Member.objects.create(
            member_id="CLWC-002",
            full_name="Mary Nyambura Kariuki",
            is_welfare_member=True,
            tier=self.ladies,
            join_date=date(2026, 11, 3),
        )
        WelfareContribution.objects.create(
            payment_date=date(2026, 11, 3),
            member=m_prob,
            month_covered="2026-11",
            payment_method="Cash",
            base_amount_kes=Decimal("500.00"),
            recorded_by="Treasurer",
        )
        s2 = compute_single_member_eligibility(m_prob, as_of_date=self.today, settings_obj=self.cfg)
        self.assertEqual(s2.months_since_join, 2)
        self.assertEqual(s2.eligibility_status, "PROBATION")

        # 3. IN ARREARS: joined July (6 mo expected = 900 for Youth), paid only 300 -> 600 arrears = 4.0 mo (> 2)
        m_arr = Member.objects.create(
            member_id="CLWC-003",
            full_name="Brian Mutua Musyoka",
            is_welfare_member=True,
            tier=self.youth,
            join_date=date(2026, 7, 4),
        )
        WelfareContribution.objects.create(
            payment_date=date(2026, 7, 4),
            member=m_arr,
            month_covered="2026-07",
            payment_method="Cash",
            base_amount_kes=Decimal("300.00"),
            recorded_by="Treasurer",
        )
        s3 = compute_single_member_eligibility(m_arr, as_of_date=self.today, settings_obj=self.cfg)
        self.assertEqual(s3.arrears_kes, Decimal("600.00"))
        self.assertEqual(s3.months_in_arrears, Decimal("4.0"))
        self.assertEqual(s3.eligibility_status, "IN ARREARS")

        # 4. ELIGIBLE (OVERRIDE): Force Eligible overrides arrears
        m_ovr = Member.objects.create(
            member_id="CLWC-004",
            full_name="Esther Chebet Langat",
            is_welfare_member=True,
            tier=self.ladies,
            join_date=date(2026, 7, 2),
            pastoral_override=Member.PastoralOverride.FORCE_ELIGIBLE,
            override_reason="Widow on pastoral care plan",
        )
        s4 = compute_single_member_eligibility(m_ovr, as_of_date=self.today, settings_obj=self.cfg)
        self.assertEqual(s4.eligibility_status, "ELIGIBLE (OVERRIDE)")

        # 5 & 6. INACTIVE and SUSPENDED accrue zero arrears
        m_inact = Member.objects.create(
            member_id="CLWC-005",
            full_name="Ruth Moraa Nyaboke",
            is_welfare_member=True,
            tier=self.ladies,
            join_date=date(2026, 7, 4),
            status=Member.Status.INACTIVE,
        )
        m_susp = Member.objects.create(
            member_id="CLWC-006",
            full_name="Samuel Kiprono Rotich",
            is_welfare_member=True,
            tier=self.men,
            join_date=date(2026, 7, 4),
            status=Member.Status.SUSPENDED,
        )
        s5 = compute_single_member_eligibility(m_inact, as_of_date=self.today, settings_obj=self.cfg)
        s6 = compute_single_member_eligibility(m_susp, as_of_date=self.today, settings_obj=self.cfg)
        self.assertEqual(s5.arrears_kes, Decimal("0.00"))
        self.assertEqual(s5.eligibility_status, "INACTIVE")
        self.assertEqual(s6.arrears_kes, Decimal("0.00"))
        self.assertEqual(s6.eligibility_status, "SUSPENDED")

    def test_contribution_ref_uniqueness_topup_blocking_and_payment_status(self):
        m = Member.objects.create(
            member_id="CLWC-020",
            full_name="Jackie Achieng Odhiambo",
            is_welfare_member=True,
            tier=self.ladies,
        )
        c1 = WelfareContribution(
            payment_date=self.today,
            member=m,
            month_covered="2026-12",
            payment_method="M-PESA",
            transaction_ref="QWE1234567",
            base_amount_kes=Decimal("250.00"),
            topup_amount_kes=Decimal("100.00"),
            recorded_by="Treasurer",
        )
        c1.full_clean()
        c1.save()
        self.assertEqual(c1.total_paid_kes, Decimal("350.00"))
        self.assertEqual(c1.payment_status, "WITH TOP-UP")

        # Duplicate non-empty transaction_ref rejected
        dup = WelfareContribution(
            payment_date=self.today,
            member=m,
            month_covered="2026-12",
            payment_method="M-PESA",
            transaction_ref="qwe1234567",
            base_amount_kes=Decimal("250.00"),
            recorded_by="Treasurer",
        )
        with self.assertRaises(ValidationError):
            dup.full_clean()

        # Partial payment status
        c_part = WelfareContribution.objects.create(
            payment_date=self.today,
            member=m,
            month_covered="2026-11",
            payment_method="Cash",
            base_amount_kes=Decimal("100.00"),
            recorded_by="Treasurer",
        )
        self.assertEqual(c_part.payment_status, "PARTIAL")

        # Disable voluntary top-ups -> new top-ups blocked & historical top-up status flips
        self.cfg.min_voluntary_topup_allowed = False
        self.cfg.save()
        self.assertEqual(c1.compute_payment_status(self.cfg), "TOP-UP BLOCKED")

        blocked = WelfareContribution(
            payment_date=self.today,
            member=m,
            month_covered="2026-10",
            payment_method="Cash",
            base_amount_kes=Decimal("250.00"),
            topup_amount_kes=Decimal("50.00"),
            recorded_by="Treasurer",
        )
        with self.assertRaises(ValidationError):
            blocked.full_clean()

    def test_cumulative_event_cap_check_and_double_entry_6_point_audit(self):
        m = Member.objects.create(
            member_id="CLWC-030",
            full_name="Grace Wanjiku Mwangi",
            is_welfare_member=True,
            tier=self.ladies,
            join_date=date(2026, 7, 1),
        )
        Dependant.objects.create(
            member=m,
            dependant_name="Joseph Mwangi Kinyua",
            relationship="Father",
            date_added=date(2026, 7, 1),
        )
        # Collect KES 25,000 into Welfare Pool
        WelfareContribution.objects.create(
            payment_date=date(2026, 11, 1),
            member=m,
            month_covered="2026-11",
            payment_method="M-PESA",
            transaction_ref="MPESA99901",
            base_amount_kes=Decimal("1500.00"),
            topup_amount_kes=Decimal("23500.00"),
            recorded_by="Treasurer",
        )
        # MMF movements: Deposit 10,000, Interest 120, Charge 30, Withdrawal 4,000 -> MMF = 6,090
        MMFTransaction.objects.create(
            txn_date=date(2026, 11, 5),
            txn_type=MMFTransaction.TxnType.DEPOSIT,
            reference="CIC-DEP-1",
            amount_kes=Decimal("10000.00"),
            approved_by="Chair",
        )
        MMFTransaction.objects.create(
            txn_date=date(2026, 11, 20),
            txn_type=MMFTransaction.TxnType.INTEREST,
            reference="CIC-INT-1",
            amount_kes=Decimal("120.00"),
            approved_by="Treasurer",
        )
        MMFTransaction.objects.create(
            txn_date=date(2026, 11, 25),
            txn_type=MMFTransaction.TxnType.CHARGE,
            reference="CIC-CHG-1",
            amount_kes=Decimal("30.00"),
            approved_by="Treasurer",
        )
        MMFTransaction.objects.create(
            txn_date=date(2026, 12, 1),
            txn_type=MMFTransaction.TxnType.WITHDRAWAL,
            reference="CIC-WDL-1",
            amount_kes=Decimal("4000.00"),
            approved_by="Chair",
        )
        mmf_rows, has_neg, mmf_bal = get_mmf_ledger_with_running_balance()
        self.assertFalse(has_neg)
        self.assertEqual(mmf_bal, Decimal("6090.00"))

        # Bereavement EVT-2026-01:
        # 10,000 Welfare Pool + 4,000 Welfare Pool = 14,000 (WITHIN CAP 15,000)
        # + 8,000 Main Church Contribution (does NOT count toward Welfare Pool cap!)
        WelfareDisbursement.objects.create(
            event_id="EVT-2026-01",
            disbursement_date=date(2026, 12, 5),
            event_type="Bereavement",
            member=m,
            beneficiary_name="Grace Wanjiku Family",
            beneficiary_type="Active Member",
            fund_source="Welfare Pool",
            expense_category="Direct Family Support",
            amount_kes=Decimal("10000.00"),
            approved_by="Chair",
        )
        WelfareDisbursement.objects.create(
            event_id="EVT-2026-01",
            disbursement_date=date(2026, 12, 5),
            event_type="Bereavement",
            member=m,
            beneficiary_name="Grace Wanjiku Family",
            beneficiary_type="Active Member",
            fund_source="Welfare Pool",
            expense_category="Transport",
            amount_kes=Decimal("4000.00"),
            approved_by="Chair",
        )
        WelfareDisbursement.objects.create(
            event_id="EVT-2026-01",
            disbursement_date=date(2026, 12, 5),
            event_type="Bereavement",
            member=m,
            beneficiary_name="Grace Wanjiku Family",
            beneficiary_type="Active Member",
            fund_source="Main Church Contribution",
            expense_category="Food & Catering",
            amount_kes=Decimal("8000.00"),
            approved_by="Chair",
        )

        disb_rows, over_cap = get_disbursements_with_cap_check(settings_obj=self.cfg)
        self.assertEqual(over_cap, 0)
        self.assertTrue(all(r.cap_check == "WITHIN CAP" for r in disb_rows))

        # Check Dashboard double-entry identity & 6/6 Health Score
        # Net Pool = 25000 + 120 - 30 - 14000 = 11,090.00
        # Operating Float = 25000 - 10000 + 4000 - 14000 = 5,000.00
        # MMF Balance = 6,090.00 -> 6,090 + 5,000 = 11,090.00 (0.00 variance!)
        snap = compute_welfare_dashboard_snapshot(as_of_date=self.today)
        self.assertEqual(snap["net_welfare_pool_balance"], Decimal("11090.00"))
        self.assertEqual(snap["operating_cash_float"], Decimal("5000.00"))
        self.assertEqual(snap["current_mmf_balance"], Decimal("6090.00"))
        self.assertEqual(snap["ledger_variance"], Decimal("0.00"))
        self.assertEqual(snap["health_score"], 6)

        # Add KES 2,000 more from Welfare Pool to EVT-2026-01 -> 16,000 > 15,000 OVER CAP!
        WelfareDisbursement.objects.create(
            event_id="EVT-2026-01",
            disbursement_date=date(2026, 12, 6),
            event_type="Bereavement",
            member=m,
            beneficiary_name="Grace Wanjiku Family",
            beneficiary_type="Active Member",
            fund_source="Welfare Pool",
            expense_category="Miscellaneous",
            amount_kes=Decimal("2000.00"),
            approved_by="Chair",
        )
        _, over_cap_after = get_disbursements_with_cap_check(settings_obj=self.cfg)
        self.assertEqual(over_cap_after, 4)

        # Missing M-PESA ref drops 6-Point Health Score from 6 to 5
        WelfareContribution.objects.create(
            payment_date=self.today,
            member=m,
            month_covered="2026-12",
            payment_method="M-PESA",
            transaction_ref="",
            base_amount_kes=Decimal("250.00"),
            recorded_by="Treasurer",
        )
        snap_missing = compute_welfare_dashboard_snapshot(as_of_date=self.today)
        self.assertEqual(snap_missing["health_score"], 5)

    def test_pdf_and_excel_exports_and_idempotent_workbook_importer(self):
        # 1. Import reference/CLWC_Welfare_Production.xlsx twice idempotently
        call_command("import_welfare_excel", "reference/CLWC_Welfare_Production.xlsx")
        call_command("import_welfare_excel", "reference/CLWC_Welfare_Production.xlsx")
        self.assertEqual(WelfareTier.objects.count(), 3)

        # 2. Populate a copy of reference/CLWC_Welfare_Production.xlsx with real rows and import twice
        wb = openpyxl.load_workbook("reference/CLWC_Welfare_Production.xlsx")
        ws_m = wb["02_Members"]
        ws_m["D10"] = "CLWC-101"
        ws_m["E10"] = "Eli Kipchumba Korir"
        ws_m["F10"] = "0768234567"
        ws_m["G10"] = "Youth"
        ws_m["H10"] = date(2026, 8, 1)
        ws_m["J10"] = "Active"
        ws_m["K10"] = "None"

        ws_d = wb["03_Dependants"]
        ws_d["D10"] = "DEP-101"
        ws_d["E10"] = "Eli Kipchumba Korir"
        ws_d["G10"] = "Faith Jepchirchir Korir"
        ws_d["H10"] = "Spouse"
        ws_d["I10"] = date(2026, 8, 1)

        ws_c = wb["04_Contributions_Ledger"]
        ws_c["D10"] = "RCP-1001"
        ws_c["E10"] = date(2026, 12, 5)
        ws_c["F10"] = "Eli Kipchumba Korir"
        ws_c["J10"] = "2026-12"
        ws_c["K10"] = "M-PESA"
        ws_c["L10"] = "IMP9876543"
        ws_c["M10"] = 150
        ws_c["N10"] = 300
        ws_c["Q10"] = "Treasurer"

        with tempfile.NamedTemporaryFile(suffix=".xlsx", delete=False) as tmp:
            tmp_path = Path(tmp.name)
        try:
            wb.save(tmp_path)
            call_command("import_welfare_excel", str(tmp_path))
            call_command("import_welfare_excel", str(tmp_path))
        finally:
            tmp_path.unlink(missing_ok=True)

        member = Member.objects.get(member_id="CLWC-101")
        self.assertEqual(WelfareContribution.objects.filter(receipt_no="RCP-1001").count(), 1)
        self.assertEqual(Dependant.objects.filter(dependant_id="DEP-101").count(), 1)

        # 3. Verify 1-Page A4 Member Welfare Statement PDF
        stmt_pdf = generate_member_welfare_statement_pdf(member, as_of_date=self.today)
        reader = PdfReader(io.BytesIO(stmt_pdf))
        self.assertEqual(len(reader.pages), 1)
        pdf_text = reader.pages[0].extract_text()
        self.assertIn("Eli Kipchumba Korir", pdf_text)
        self.assertIn("CLWC-101", pdf_text)
        self.assertIn("Faith Jepchirchir Korir", pdf_text)

        # 4. Verify 1-Page A4 Executive Report PDF
        exec_pdf = generate_welfare_executive_pdf(as_of_date=self.today)
        exec_reader = PdfReader(io.BytesIO(exec_pdf))
        self.assertEqual(len(exec_reader.pages), 1)
        self.assertIn("WELFARE EXECUTIVE FINANCIAL REPORT", exec_reader.pages[0].extract_text())

        # 5. Verify Excel Workbook export contains live formulas across sheets
        xlsx_bytes = generate_welfare_excel_workbook(as_of_date=self.today)
        out_wb = openpyxl.load_workbook(io.BytesIO(xlsx_bytes), data_only=False)
        self.assertIn("01_Executive_Summary", out_wb.sheetnames)
        self.assertIn("04_Contributions_Ledger", out_wb.sheetnames)
        self.assertTrue(str(out_wb["01_Executive_Summary"]["B10"].value).startswith("="))
        self.assertEqual(out_wb["01_Executive_Summary"]["B11"].value, "=B6+B7+B8-B9-B10")
        self.assertEqual(out_wb["01_Executive_Summary"]["B14"].value, "=B11-(B12+B13)")


class WelfareLedgerPaginationHTTPTests(TestCase):
    def setUp(self):
        cfg = ensure_welfare_defaults()
        cfg.welfare_start_date = date(2026, 12, 1)
        cfg.probation_months = 3
        cfg.save()
        user = User.objects.create_superuser(
            username="welfare_ledger_admin", email="welfare-ledger@clwc.org", password="StrongPassword!2026"
        )
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = RoleChoices.SUPER_ADMIN
        profile.save()
        profile.sync_group_membership()
        self.client.force_login(user)
        tier = WelfareTier.objects.get(name="Men")
        for index in range(18):
            member = Member.objects.create(
                member_id=f"WPG-{index:03d}",
                full_name=f"Pagination Welfare {index:02d}",
                is_welfare_member=True,
                tier=tier,
                join_date=date(2026, 12, 1),
            )
            WelfareContribution.objects.create(
                payment_date=date(2026, 12, 13),
                member=member,
                month_covered="2026-12",
                payment_method="Cash",
                base_amount_kes=Decimal("250.00"),
                recorded_by="Treasurer",
            )
            MMFTransaction.objects.create(
                txn_date=date(2026, 12, 13),
                txn_type=MMFTransaction.TxnType.DEPOSIT,
                reference=f"PAGE-MMF-{index:03d}",
                amount_kes=Decimal("100.00"),
                approved_by="Treasurer",
            )
            WelfareDisbursement.objects.create(
                event_id=f"PAGE-EVT-{index:03d}",
                disbursement_date=date(2026, 12, 13),
                event_type="Medical/Special",
                beneficiary_name=f"Pagination Beneficiary {index:02d}",
                fund_source="Welfare Pool",
                expense_category="Direct Family Support",
                amount_kes=Decimal("50.00"),
                approved_by="Treasurer",
            )

    def test_welfare_ledgers_paginate_htmx_and_keep_filter_query(self):
        requests = (
            (
                "welfare:contributions",
                "?q=Pagination&month=2026-12&method=Cash&per_page=15&page=2",
                ("month=2026-12", "method=Cash", "per_page=15"),
            ),
            (
                "welfare:mmf",
                "?q=PAGE-MMF&type=MMF+Deposit&month=2026-12&per_page=15&page=2",
                ("type=MMF", "month=2026-12", "per_page=15"),
            ),
            (
                "welfare:disbursements",
                "?q=PAGE-EVT&fund=Welfare+Pool&category=Direct+Family+Support&month=2026-12&per_page=15&page=2",
                ("fund=Welfare", "category=Direct", "month=2026-12", "per_page=15"),
            ),
            (
                "welfare:eligibility",
                "?q=Pagination&tier=Men&standing=PROBATION&per_page=15&page=2",
                ("tier=Men", "standing=PROBATION", "per_page=15"),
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


class WelfareRapidEntryTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        tier = WelfareTier.objects.get(name="Men")
        self.member = Member.objects.create(
            member_id="RAPID-WLF-001", full_name="Rapid Welfare Member", is_welfare_member=True, tier=tier,
        )
        user = User.objects.create_user(
            username="rapid_welfare_treasurer", email="rapid-welfare@clwc.org", password="StrongPassword!2026",
        )
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = RoleChoices.TREASURER
        profile.save()
        profile.sync_group_membership()
        self.client.force_login(user)

    def test_welfare_save_and_add_another_keeps_month_date_and_method_sticky(self):
        response = self.client.post(
            reverse("welfare:contributions"),
            {
                "payment_date": "2026-12-15", "member": self.member.pk, "month_covered": "2026-12",
                "payment_method": "Cash", "transaction_ref": "", "base_amount_kes": "250.00",
                "topup_amount_kes": "0.00", "recorded_by": "Treasurer", "save_and_add_another": "on",
            },
            HTTP_HX_REQUEST="true", secure=True,
        )
        self.assertEqual(response.status_code, 204)
        self.assertIn("batch=1", response["HX-Redirect"])
        refreshed = self.client.get(response["HX-Redirect"], secure=True)
        self.assertEqual(refreshed.status_code, 200)
        self.assertEqual(refreshed.context["form"]["payment_date"].value(), "2026-12-15")
        self.assertEqual(refreshed.context["form"]["month_covered"].value(), "2026-12")
        self.assertEqual(refreshed.context["form"]["payment_method"].value(), "Cash")
        self.assertEqual(refreshed.context["batch_count"], "1")
        self.assertFalse(refreshed.context["form"]["member"].value())
        self.assertFalse(refreshed.context["form"]["base_amount_kes"].value())
        self.assertFalse(refreshed.context["form"]["transaction_ref"].value())
        self.assertContains(refreshed, "toast-success")


class GroupRepFollowUpTests(TestCase):
    def setUp(self):
        settings = ensure_welfare_defaults()
        settings.welfare_start_date = date(2020, 1, 1)
        settings.probation_months = 3
        settings.save()
        self.men = WelfareTier.objects.get(name="Men")
        self.ladies = WelfareTier.objects.get(name="Ladies")
        self.duke_member = Member.objects.create(
            member_id="REP-DUKE-001", full_name="Duke Group Filter Member", is_welfare_member=True, tier=self.men,
            join_date=date(2020, 1, 1),
        )
        self.jackie_member = Member.objects.create(
            member_id="REP-JACKIE-001", full_name="Jackie Group Filter Member", is_welfare_member=True, tier=self.ladies,
            join_date=date(2020, 1, 1),
        )
        self.user = User.objects.create_superuser(
            username="group_rep_admin", email="group-rep@clwc.org", password="StrongPassword!2026",
        )
        self.client.force_login(self.user)

    def test_group_rep_filter_and_arrears_reminder_use_church_payment_details(self):
        from apps.core.models import ChurchProfile

        profile = ChurchProfile.load()
        profile.welfare_paybill_or_till = "123456"
        profile.welfare_account_name = "Welfare Pool"
        profile.save()
        url = reverse("welfare:eligibility")
        response = self.client.get(url + "?group_rep=Duke&standing=IN+ARREARS", secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Duke Group Filter Member")
        self.assertNotContains(response, "Jackie Group Filter Member")
        self.assertContains(response, "Copy WhatsApp reminder")
        self.assertContains(response, "123456")
