"""Automated tests for Core Directory, Neon DB routing, RBAC, Immutable AuditLog, and Bootstrap CLI."""

from __future__ import annotations

import os
import re
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.sunday.models import SundayServiceOffering
from apps.welfare.models import WelfareContribution, WelfareTier, ensure_welfare_defaults
from clwc_project.settings import build_database_config, resolve_runtime_security

from .audit import record_audit_log
from .models import AuditLog, Dependant, Member, RoleChoices, UserProfile

User = get_user_model()


class DatabaseConfigRoutingTests(TestCase):
    def test_sqlite_fallback_when_no_database_url(self):
        cfg = build_database_config(argv=["manage.py", "runserver"], environ={})
        self.assertEqual(cfg["ENGINE"], "django.db.backends.sqlite3")

    def test_neon_pooled_runtime_vs_direct_migration_url(self):
        env = {
            "DATABASE_URL": "postgresql://neondb_owner:secret@ep-cool-pooler.us-east-2.aws.neon.tech/neondb?sslmode=require",
            "DIRECT_URL": "postgresql://neondb_owner:secret@ep-cool.us-east-2.aws.neon.tech/neondb?sslmode=require",
        }
        runtime_cfg = build_database_config(argv=["gunicorn"], environ=env)
        self.assertIn("-pooler", runtime_cfg["HOST"])
        self.assertTrue(runtime_cfg.get("DISABLE_SERVER_SIDE_CURSORS"))
        self.assertEqual(runtime_cfg["CONN_MAX_AGE"], 0)

        migrate_cfg = build_database_config(argv=["manage.py", "migrate"], environ=env)
        self.assertNotIn("-pooler", migrate_cfg["HOST"])
        self.assertFalse(migrate_cfg.get("DISABLE_SERVER_SIDE_CURSORS", False))

    def test_local_vs_render_security_and_csv_hosts_origins(self):
        local_sec = resolve_runtime_security(environ={})
        self.assertTrue(local_sec["DEBUG"])
        self.assertFalse(local_sec["SECURE_SSL_REDIRECT"])
        self.assertFalse(local_sec["SESSION_COOKIE_SECURE"])
        self.assertFalse(local_sec["CSRF_COOKIE_SECURE"])

        render_sec = resolve_runtime_security(
            environ={
                "RENDER": "true",
                "SECRET_KEY": "test-secret-key-for-deploy-check-1234567890",
                "ALLOWED_HOSTS": "clwc.onrender.com,.onrender.com",
                "CSRF_TRUSTED_ORIGINS": "https://*.onrender.com",
            }
        )
        self.assertFalse(render_sec["DEBUG"])
        self.assertTrue(render_sec["SECURE_SSL_REDIRECT"])
        self.assertTrue(render_sec["SESSION_COOKIE_SECURE"])
        self.assertTrue(render_sec["CSRF_COOKIE_SECURE"])
        self.assertEqual(render_sec["ALLOWED_HOSTS"], ["clwc.onrender.com", ".onrender.com"])
        self.assertEqual(render_sec["CSRF_TRUSTED_ORIGINS"], ["https://*.onrender.com"])
        self.assertGreaterEqual(len(render_sec["SECRET_KEY"]), 50)


class DirectoryAndAuditTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.men_tier = WelfareTier.objects.get(name="Men")

    def test_unique_member_id_and_case_insensitive_full_name(self):
        m1 = Member(
            member_id="CLWC-001",
            full_name="Duke Otieno Ouma",
            phone_number="0712345678",
            is_welfare_member=True,
            tier=self.men_tier,
        )
        m1.full_clean()
        m1.save()

        dup_name = Member(
            member_id="CLWC-002",
            full_name="duke otieno ouma",
            is_welfare_member=True,
            tier=self.men_tier,
        )
        with self.assertRaises(ValidationError):
            dup_name.full_clean()

    def test_force_eligible_requires_override_reason(self):
        m = Member(
            full_name="Esther Chebet Langat",
            is_welfare_member=True,
            tier=self.men_tier,
            pastoral_override=Member.PastoralOverride.FORCE_ELIGIBLE,
            override_reason="",
        )
        with self.assertRaises(ValidationError) as ctx:
            m.full_clean()
        self.assertIn("override_reason", ctx.exception.message_dict)

    def test_general_congregant_has_zero_monthly_rate_and_cannot_sponsor_welfare_dependant(self):
        cong = Member(
            full_name="Visitor John Kariuki",
            is_welfare_member=False,
        )
        cong.full_clean()
        cong.save()
        self.assertTrue(cong.member_id.startswith("CONG-"))
        self.assertEqual(cong.monthly_rate, Decimal("0.00"))

        dep = Dependant(member=cong, dependant_name="Child Kariuki", relationship="Child")
        with self.assertRaises(ValidationError):
            dep.full_clean()

    def test_audit_log_is_strictly_immutable(self):
        entry = record_audit_log(
            user=None,
            action="CREATE",
            model_name="TestModel",
            object_id="1",
            object_repr="Test Record",
            changes={"amount": "250.00"},
        )
        entry.action = "TAMPERED"
        with self.assertRaises(PermissionDenied):
            entry.save()
        with self.assertRaises(PermissionDenied):
            entry.delete()
        with self.assertRaises(PermissionDenied):
            AuditLog.objects.all().delete()
        with self.assertRaises(PermissionDenied):
            AuditLog.objects.all().update(action="TAMPERED")

    def test_init_church_system_bootstraps_roles_and_superuser_idempotently(self):
        with patch.dict(
            os.environ,
            {
                "DJANGO_SUPERUSER_EMAIL": "treasury@clwc-iphca.org",
                "DJANGO_SUPERUSER_PASSWORD": "StrongChurchPassword!2026",
                "DJANGO_SUPERUSER_USERNAME": "clwc_admin",
            },
        ):
            call_command("init_church_system")
            call_command("init_church_system")

        admin_user = User.objects.get(username="clwc_admin")
        self.assertTrue(admin_user.is_superuser)
        self.assertEqual(admin_user.profile.effective_role, RoleChoices.SUPER_ADMIN)


class RBACAuthorizationTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.men_tier = WelfareTier.objects.get(name="Men")
        self.member = Member.objects.create(
            member_id="CLWC-010",
            full_name="Peter Kamau Njoroge",
            is_welfare_member=True,
            tier=self.men_tier,
        )

        self.treasurer = self._make_user("treasurer_u", RoleChoices.TREASURER)
        self.secretary = self._make_user("secretary_u", RoleChoices.SECRETARY)
        self.pastor = self._make_user("pastor_u", RoleChoices.PASTOR_COMMITTEE)

    def _make_user(self, username: str, role: str):
        u = User.objects.create_user(username=username, email=f"{username}@clwc.org", password="TestPassword!2026")
        p, _ = UserProfile.objects.get_or_create(user=u)
        p.role = role
        p.save()
        p.sync_group_membership()
        return u

    def test_pastor_can_override_eligibility_but_cannot_post_finances(self):
        self.client.force_login(self.pastor)
        # Can view dashboards (follow secure=True since SECURE_SSL_REDIRECT=True when DEBUG=False)
        resp = self.client.get(reverse("welfare:dashboard"), secure=True)
        self.assertEqual(resp.status_code, 200)

        # Can post pastoral override
        ov_resp = self.client.post(
            reverse("core:member_override", args=[self.member.pk]),
            {
                "pastoral_override": Member.PastoralOverride.FORCE_ELIGIBLE,
                "override_reason": "Approved by Senior Pastor during bereavement care",
            },
            secure=True,
        )
        self.assertEqual(ov_resp.status_code, 302)
        self.member.refresh_from_db()
        self.assertEqual(self.member.pastoral_override, Member.PastoralOverride.FORCE_ELIGIBLE)

        # Cannot post welfare contribution
        fin_resp = self.client.post(
            reverse("welfare:contributions"),
            {
                "payment_date": "2026-12-15",
                "member": self.member.pk,
                "month_covered": "2026-12",
                "payment_method": "Cash",
                "base_amount_kes": "250.00",
                "topup_amount_kes": "0.00",
                "recorded_by": "Pastor",
            },
            secure=True,
        )
        self.assertEqual(fin_resp.status_code, 403)

    def test_secretary_can_record_sunday_service_and_members_but_not_tithes_or_overrides(self):
        self.client.force_login(self.secretary)
        svc_resp = self.client.post(
            reverse("sunday:offerings"),
            {
                "service_date": "2026-12-13",
                "service_type": "Combined Sunday Service",
                "attendance_count": 145,
                "offertory_kes": "12000.00",
                "love_offering_kes": "3000.00",
                "thanksgiving_kes": "5000.00",
                "cash_amount_kes": "8000.00",
                "mpesa_bank_amount_kes": "12000.00",
                "counted_by_primary": "Usher Jane",
                "counted_by_secondary": "Elder Mark",
            },
            secure=True,
        )
        self.assertEqual(svc_resp.status_code, 302)

        # Secretary cannot record per-person tithes or pastoral overrides
        tithe_resp = self.client.post(
            reverse("sunday:tithes"),
            {
                "service_date": "2026-12-13",
                "member": self.member.pk,
                "payment_method": "Cash",
                "amount_kes": "1500.00",
                "recorded_by": "Sec",
            },
            secure=True,
        )
        self.assertEqual(tithe_resp.status_code, 403)

        ov_resp = self.client.post(
            reverse("core:member_override", args=[self.member.pk]),
            {"pastoral_override": "Force Eligible", "override_reason": "Test"},
            secure=True,
        )
        self.assertEqual(ov_resp.status_code, 403)

    def test_treasurer_can_post_finances_across_both_funds(self):
        self.client.force_login(self.treasurer)
        c_resp = self.client.post(
            reverse("welfare:contributions"),
            {
                "payment_date": "2026-12-15",
                "member": self.member.pk,
                "month_covered": "2026-12",
                "payment_method": "M-PESA",
                "transaction_ref": "QKL9876543",
                "base_amount_kes": "250.00",
                "topup_amount_kes": "50.00",
                "recorded_by": "Treasurer",
            },
            secure=True,
        )
        self.assertEqual(c_resp.status_code, 302)


class FullWebUIAndExportHTTPTests(TestCase):
    """End-to-end HTTP smoke & template verification across all views, HTMX partials, and exports."""

    def setUp(self):
        ensure_welfare_defaults()
        self.admin = User.objects.create_superuser(
            username="super_treasurer",
            email="super@clwc.org",
            password="StrongPassword!2026",
        )
        p, _ = UserProfile.objects.get_or_create(user=self.admin)
        p.role = RoleChoices.SUPER_ADMIN
        p.save()
        p.sync_group_membership()

        men = WelfareTier.objects.get(name="Men")
        self.member = Member.objects.create(
            member_id="CLWC-050",
            full_name="James Mwangi Waweru",
            phone_number="0745678901",
            is_welfare_member=True,
            tier=men,
        )

    def test_all_screens_htmx_endpoints_and_exports_return_200(self):
        # Unauthenticated healthcheck works
        hz = self.client.get(reverse("core:healthz"), secure=True)
        self.assertEqual(hz.status_code, 200)

        # Login page works
        lg = self.client.get(reverse("core:login"), secure=True)
        self.assertEqual(lg.status_code, 200)

        self.client.force_login(self.admin)
        urls_to_check = [
            reverse("core:home"),
            reverse("core:members"),
            reverse("core:dependants"),
            reverse("core:audit_logs"),
            reverse("welfare:dashboard"),
            reverse("welfare:contributions"),
            f"{reverse('welfare:member_rate_preview')}?member={self.member.pk}",
            reverse("welfare:mmf"),
            reverse("welfare:disbursements"),
            reverse("welfare:eligibility"),
            f"{reverse('welfare:statement')}?member={self.member.pk}",
            reverse("welfare:statement_pdf", args=[self.member.pk]),
            reverse("welfare:export_dashboard_pdf"),
            reverse("welfare:export_workbook_xlsx"),
            reverse("welfare:settings"),
            reverse("sunday:dashboard"),
            reverse("sunday:tithes"),
            f"{reverse('sunday:tithe_statement')}?member={self.member.pk}",
            reverse("sunday:tithe_statement_pdf", args=[self.member.pk]),
            reverse("sunday:offerings"),
            reverse("sunday:expenses"),
            reverse("sunday:export_report_pdf"),
            reverse("sunday:export_workbook_xlsx"),
        ]
        for url in urls_to_check:
            with self.subTest(url=url):
                resp = self.client.get(url, secure=True)
                self.assertEqual(resp.status_code, 200)

        settings_resp = self.client.get(reverse("welfare:settings"), secure=True)
        setting_ids = re.findall(rb'\bid="([^"]+)"', settings_resp.content)
        self.assertEqual(len(setting_ids), len(set(setting_ids)), "Welfare settings must not render duplicate element IDs.")

        # HTMX partial requests
        for hx_url in (
            reverse("core:members"),
            reverse("core:dependants"),
            reverse("welfare:contributions"),
            reverse("welfare:eligibility"),
            reverse("sunday:tithes"),
        ):
            with self.subTest(hx_url=hx_url):
                resp = self.client.get(hx_url, HTTP_HX_REQUEST="true", secure=True)
                self.assertEqual(resp.status_code, 200)

    def test_welfare_tier_settings_forms_have_unique_ids_and_save_with_prefix(self):
        self.client.force_login(self.admin)
        tier = WelfareTier.objects.get(name="Men")
        response = self.client.get(reverse("welfare:settings"), secure=True)
        self.assertContains(response, f'name="tier-{tier.pk}-monthly_rate_kes"')
        self.assertContains(response, f'id="id_tier-{tier.pk}-monthly_rate_kes"')

        response = self.client.post(
            reverse("welfare:settings"),
            {
                "form_type": "tier",
                "tier_id": tier.pk,
                f"tier-{tier.pk}-monthly_rate_kes": "275.00",
                f"tier-{tier.pk}-group_rep": "Duke",
                f"tier-{tier.pk}-notes": "Verified settings update",
            },
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        tier.refresh_from_db()
        self.assertEqual(tier.monthly_rate_kes, Decimal("275.00"))
        self.assertTrue(AuditLog.objects.filter(model_name="WelfareTier", object_id=str(tier.pk)).exists())


class CoreLedgerPaginationHTTPTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.admin = User.objects.create_superuser(
            username="ledger_admin", email="ledger-admin@clwc.org", password="StrongPassword!2026"
        )
        profile, _ = UserProfile.objects.get_or_create(user=self.admin)
        profile.role = RoleChoices.SUPER_ADMIN
        profile.save()
        profile.sync_group_membership()
        self.client.force_login(self.admin)
        tier = WelfareTier.objects.get(name="Men")
        for index in range(18):
            member = Member.objects.create(
                member_id=f"PAGE-{index:03d}",
                full_name=f"Pagination Person {index:02d}",
                is_welfare_member=True,
                tier=tier,
            )
            Dependant.objects.create(
                member=member,
                dependant_name=f"Pagination Dependent {index:02d}",
                relationship="Child",
            )
            record_audit_log(
                user=self.admin,
                action="PAGINATION_TEST",
                instance=member,
                fund_pillar=AuditLog.FundPillar.SHARED,
                changes={"index": index},
            )

    def test_core_ledgers_return_filtered_htmx_partials_and_full_pages(self):
        requests = (
            (
                "core:members",
                "?q=Pagination&scope=welfare&tier=Men&status=Active&per_page=15&page=2",
                ("scope=welfare", "tier=Men", "status=Active", "per_page=15"),
            ),
            (
                "core:dependants",
                "?q=Pagination&relationship=Child&per_page=15&page=2",
                ("relationship=Child", "per_page=15"),
            ),
            (
                "core:audit_logs",
                "?q=Pagination&pillar=SHARED&per_page=15&page=2",
                ("pillar=SHARED", "per_page=15"),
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

    def test_boosted_htmx_navigation_keeps_the_full_shell(self):
        response = self.client.get(
            reverse("core:members"), HTTP_HX_REQUEST="true", HTTP_HX_BOOSTED="true", secure=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "<!doctype html")


class HTMXDrawerWorkflowHTTPTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.tier = WelfareTier.objects.get(name="Men")
        self.member = Member.objects.create(
            member_id="DRAWER-001",
            full_name="Drawer Test Member",
            is_welfare_member=True,
            tier=self.tier,
        )
        self.admin = User.objects.create_superuser(
            username="drawer_admin", email="drawer-admin@clwc.org", password="StrongPassword!2026"
        )
        self.client.force_login(self.admin)

    def assert_htmx_form_error(self, route, form_id, data, retained_value):
        response = self.client.post(
            reverse(route), data, HTTP_HX_REQUEST="true", secure=True
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["HX-Reselect"], f"#{form_id}")
        self.assertEqual(response["HX-Retarget"], f"#{form_id}")
        self.assertEqual(response["HX-Reswap"], "outerHTML")
        self.assertContains(response, retained_value)

    def test_invalid_drawer_posts_reselect_bound_forms_for_all_entry_workflows(self):
        WelfareContribution.objects.create(
            payment_date="2026-12-15",
            member=self.member,
            month_covered="2026-12",
            payment_method="M-PESA",
            transaction_ref="DRAWER-DUP-001",
            base_amount_kes=Decimal("250.00"),
            topup_amount_kes=Decimal("0.00"),
            recorded_by="Treasurer",
        )
        offerings_base = {
            "service_date": "2026-12-13",
            "service_type": SundayServiceOffering.ServiceType.FIRST_SERVICE,
            "offertory_kes": "100.00",
            "love_offering_kes": "0.00",
            "thanksgiving_kes": "0.00",
            "cash_amount_kes": "40.00",
            "mpesa_bank_amount_kes": "40.00",
            "counted_by_primary": "Usher Alice",
            "counted_by_secondary": "Usher Bob",
        }
        requests = (
            ("core:members", "member-entry-form", {"member_id": "DRAWER-001", "full_name": "Retained member"}, "Retained member"),
            ("core:dependants", "dependant-entry-form", {"dependant_name": "Retained dependant"}, "Retained dependant"),
            (
                "welfare:contributions",
                "contribution-entry-form",
                {
                    "payment_date": "2026-12-15",
                    "member": self.member.pk,
                    "month_covered": "2026-12",
                    "payment_method": "M-PESA",
                    "transaction_ref": "DRAWER-DUP-001",
                    "base_amount_kes": "250.00",
                    "topup_amount_kes": "0.00",
                    "recorded_by": "Retained recorder",
                },
                "Retained recorder",
            ),
            ("welfare:mmf", "mmf-entry-form", {"reference": "Retained MMF reference"}, "Retained MMF reference"),
            ("welfare:disbursements", "disbursement-entry-form", {"beneficiary_name": "Retained beneficiary"}, "Retained beneficiary"),
            ("sunday:tithes", "tithe-entry-form", {"recorded_by": "Retained recorder"}, "Retained recorder"),
            ("sunday:offerings", "offering-entry-form", offerings_base, "Usher Alice"),
            (
                "sunday:offerings",
                "offering-entry-form",
                {**offerings_base, "cash_amount_kes": "40.00", "mpesa_bank_amount_kes": "60.00", "counted_by_secondary": "usher alice"},
                "Usher Alice",
            ),
            ("sunday:expenses", "expense-entry-form", {"description": "Retained expense description"}, "Retained expense description"),
            (
                "welfare:dashboard",
                "welfare-reconciliation-form",
                {"actual_cash_on_hand_kes": "invalid cash", "reconciliation_notes": "Retained welfare note"},
                "Retained welfare note",
            ),
            (
                "sunday:dashboard",
                "sunday-reconciliation-form",
                {"actual_cash_float_kes": "invalid cash", "reconciliation_notes": "Retained Sunday note"},
                "Retained Sunday note",
            ),
        )
        for route, form_id, data, retained_value in requests:
            with self.subTest(route=route, form_id=form_id, data=data):
                self.assert_htmx_form_error(route, form_id, data, retained_value)

    def test_htmx_success_uses_post_redirect_get_and_surfaces_a_toast(self):
        response = self.client.post(
            reverse("welfare:contributions"),
            {
                "payment_date": "2026-12-15",
                "member": self.member.pk,
                "month_covered": "2026-12",
                "payment_method": "Cash",
                "transaction_ref": "",
                "base_amount_kes": "250.00",
                "topup_amount_kes": "0.00",
                "recorded_by": "Treasurer",
            },
            HTTP_HX_REQUEST="true",
            secure=True,
        )
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response["HX-Redirect"], reverse("welfare:contributions"))
        self.assertTrue(AuditLog.objects.filter(action="CREATE", fund_pillar=AuditLog.FundPillar.WELFARE).exists())
        refreshed = self.client.get(reverse("welfare:contributions"), secure=True)
        self.assertContains(refreshed, "toast-success")
        self.assertContains(refreshed, "Recorded receipt")

    def test_pastoral_override_missing_reason_returns_bound_form_errors(self):
        response = self.client.post(
            reverse("core:member_override", args=[self.member.pk]),
            {"pastoral_override": Member.PastoralOverride.FORCE_ELIGIBLE, "override_reason": ""},
            secure=True,
        )
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "override_reason")
        self.assertContains(response, "An explicit reason is mandatory")

    def test_drawer_forms_lock_submit_buttons_and_include_inline_spinners(self):
        page_forms = (
            ("core:members", "member-entry-form"),
            ("core:dependants", "dependant-entry-form"),
            ("welfare:contributions", "contribution-entry-form"),
            ("welfare:mmf", "mmf-entry-form"),
            ("welfare:disbursements", "disbursement-entry-form"),
            ("sunday:tithes", "tithe-entry-form"),
            ("sunday:offerings", "offering-entry-form"),
            ("sunday:expenses", "expense-entry-form"),
            ("welfare:dashboard", "welfare-reconciliation-form"),
            ("sunday:dashboard", "sunday-reconciliation-form"),
        )
        for route, form_id in page_forms:
            with self.subTest(route=route, form_id=form_id):
                response = self.client.get(reverse(route), secure=True)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, f'id="{form_id}"')
                self.assertContains(response, 'hx-disabled-elt="find button[type=\'submit\']"')
                self.assertContains(response, "submit-spinner")
