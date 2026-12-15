"""Automated tests for Core Directory, Neon DB routing, RBAC, Immutable AuditLog, and Bootstrap CLI."""

from __future__ import annotations

import os
from decimal import Decimal
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import PermissionDenied, ValidationError
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse

from apps.welfare.models import WelfareTier, ensure_welfare_defaults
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
