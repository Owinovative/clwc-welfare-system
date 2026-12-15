"""HTTP and integration coverage for single-church operations workflows."""

from datetime import date, timedelta
from decimal import Decimal
from io import BytesIO
import re

import openpyxl
from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse
from pypdf import PdfReader

from apps.sunday.models import ChurchProject, TitheRecord
from apps.welfare.models import WelfareTier, ensure_welfare_defaults

from .models import (
    AuditLog,
    ChurchAnnouncementEvent,
    ChurchAsset,
    ChurchProfile,
    Dependant,
    Member,
    PastoralCareRecord,
    RoleChoices,
    UserProfile,
    VisitorRecord,
)
from .receipt_exports import payment_receipt_pdf

User = get_user_model()


class SingleChurchOperationsHTTPTests(TestCase):
    def setUp(self):
        ensure_welfare_defaults()
        self.tier = WelfareTier.objects.get(name="Men")
        self.member = Member.objects.create(
            member_id="OPS-001",
            full_name="Operations Test Congregant",
            phone_number="0712345678",
            is_welfare_member=False,
            date_of_birth=date(date.today().year, date.today().month, 12),
            ministry_department="Choir & Praise",
        )
        self.admin = self.make_user("operations_admin", RoleChoices.SUPER_ADMIN, superuser=True)
        self.treasurer = self.make_user("operations_treasurer", RoleChoices.TREASURER)
        self.secretary = self.make_user("operations_secretary", RoleChoices.SECRETARY)
        self.pastor = self.make_user("operations_pastor", RoleChoices.PASTOR_COMMITTEE)

    @staticmethod
    def make_user(username, role, *, superuser=False):
        user = User.objects.create_user(
            username=username,
            email=f"{username}@clwc.org",
            password="StrongPassword!2026",
            is_superuser=superuser,
            is_staff=superuser,
        )
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = role
        profile.save()
        profile.sync_group_membership()
        return user

    def test_healthz_is_public_and_returns_the_render_keep_alive_contract(self):
        response = self.client.get(reverse("core:healthz_plain"))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), {"status": "ok", "service": "clwc"})

    def test_favicon_redirects_to_the_collected_church_mark(self):
        response = self.client.get(reverse("core:favicon"))
        self.assertEqual(response.status_code, 302)
        self.assertIn("clwc-logo", response["Location"])

    def test_singleton_settings_edit_and_dynamic_receipt_pdf_signatories(self):
        self.client.force_login(self.treasurer)
        payload = {
            "church_name": "CLWC Operations Test Church",
            "motto_or_tagline": "Serving together",
            "sanctuary_location": "Kasarani",
            "phone_contact": "+254700111222",
            "email_contact": "office@clwc.example",
            "welfare_paybill_or_till": "555111",
            "welfare_account_name": "Welfare Pool",
            "church_paybill_or_till": "555222",
            "church_account_name": "CLWC Tithes",
            "senior_pastor_name": "Pastor Miriam Njeri",
            "treasurer_name": "Treasurer Peter Maina",
            "welfare_chair_name": "Chair Esther Wanjiku",
            "church_secretary_name": "Secretary Mark Otieno",
        }
        response = self.client.post(reverse("core:church_settings"), payload, secure=True)
        self.assertEqual(response.status_code, 302)
        profile = ChurchProfile.load()
        self.assertEqual(profile.church_name, payload["church_name"])
        self.assertEqual(profile.welfare_paybill_or_till, "555111")
        self.assertEqual(profile.treasurer_name, "Treasurer Peter Maina")
        self.assertEqual(ChurchProfile.objects.count(), 1)
        self.assertTrue(AuditLog.objects.filter(model_name="ChurchProfile", action="UPDATE").exists())

        tithe = TitheRecord.objects.create(
            service_date=date(2026, 12, 13), member=self.member, payment_method="Cash",
            amount_kes=Decimal("1200.00"), recorded_by="Treasurer",
        )
        pdf = payment_receipt_pdf(tithe, fund="sunday")
        text = "\n".join(page.extract_text() or "" for page in PdfReader(BytesIO(pdf)).pages)
        self.assertIn("CLWC OPERATIONS TEST CHURCH", text)
        self.assertIn("555222", text)
        self.assertIn("Treasurer Peter Maina", text)

    def test_secretary_cannot_see_member_tithe_summary_or_pastoral_records(self):
        TitheRecord.objects.create(
            service_date=date(2026, 12, 13), member=self.member, payment_method="Cash",
            amount_kes=Decimal("4500.00"), recorded_by="Treasurer",
        )
        self.client.force_login(self.secretary)
        profile = self.client.get(reverse("core:member_profile", args=[self.member.pk]), secure=True)
        self.assertEqual(profile.status_code, 200)
        self.assertFalse(profile.context["show_tithes"])
        self.assertNotContains(profile, "Fund B · Tithes")
        self.assertNotContains(profile, "4,500.00")

        care = self.client.get(reverse("core:pastoral_care"), secure=True)
        self.assertEqual(care.status_code, 403)

        self.client.force_login(self.pastor)
        profile = self.client.get(reverse("core:member_profile", args=[self.member.pk]), secure=True)
        self.assertTrue(profile.context["show_tithes"])
        self.assertContains(profile, "Fund B · Tithes")
        self.assertEqual(self.client.get(reverse("core:pastoral_care"), secure=True).status_code, 200)

    def test_secretary_converts_a_visitor_to_a_non_welfare_congregant(self):
        visitor = VisitorRecord.objects.create(
            full_name="New Visitor Wanjiru", phone_number="0711222333", residential_area="Roysambu",
        )
        self.client.force_login(self.secretary)
        response = self.client.post(
            reverse("core:visitors"),
            {"action": "convert", "visitor_id": visitor.pk},
            secure=True,
        )
        self.assertEqual(response.status_code, 302)
        visitor.refresh_from_db()
        self.assertIsNotNone(visitor.linked_member_id)
        self.assertFalse(visitor.linked_member.is_welfare_member)
        self.assertEqual(visitor.follow_up_status, VisitorRecord.FollowUpStatus.JOINED)
        self.assertTrue(AuditLog.objects.filter(action="CONVERT_VISITOR", object_id=str(visitor.linked_member_id)).exists())

    def test_new_ledgers_render_htmx_fragments_and_preserve_filter_query(self):
        event_day = date.today() + timedelta(days=14)
        for index in range(16):
            VisitorRecord.objects.create(full_name=f"HTMX Visitor {index:02d}")
            ChurchAsset.objects.create(name=f"HTMX Asset {index:02d}")
            PastoralCareRecord.objects.create(
                person_name=f"HTMX Care {index:02d}", summary="Follow up", care_type="Prayer Request",
            )
            ChurchAnnouncementEvent.objects.create(
                title=f"HTMX Event {index:02d}", event_type="Announcement", event_date=event_day,
            )
            ChurchProject.objects.create(name=f"HTMX Project {index:02d}", status=ChurchProject.Status.ACTIVE)

        self.client.force_login(self.admin)
        routes = (
            ("core:visitors", "HTMX Visitor 15"),
            ("core:assets", "HTMX Asset 15"),
            ("core:pastoral_care", "HTMX Care 15"),
            ("core:events", "HTMX Event 15"),
            ("sunday:projects", "HTMX Project 15"),
        )
        for route, expected in routes:
            with self.subTest(route=route):
                query = "?q=HTMX&per_page=15&page=2"
                if route == "sunday:projects":
                    query += "&status=Active"
                response = self.client.get(
                    reverse(route) + query,
                    HTTP_HX_REQUEST="true",
                    secure=True,
                )
                self.assertEqual(response.status_code, 200)
                self.assertNotContains(response, "<!doctype html")
                self.assertContains(response, expected)
                self.assertContains(response, "q=HTMX")
                self.assertContains(response, "per_page=15")

    def test_settings_are_denied_to_secretary(self):
        self.client.force_login(self.secretary)
        self.assertEqual(self.client.get(reverse("core:church_settings"), secure=True).status_code, 403)

    def test_member_and_dependant_edits_use_drawers_and_write_update_audits(self):
        welfare_member = Member.objects.create(
            member_id="OPS-WLF-002", full_name="Drawer Edit Member", is_welfare_member=True, tier=self.tier,
        )
        dependant = Dependant.objects.create(
            member=welfare_member, dependant_name="Drawer Edit Child", relationship="Child",
        )
        self.client.force_login(self.admin)

        member_url = reverse("core:members") + f"?edit={welfare_member.pk}"
        profile_page = self.client.get(reverse("core:member_profile", args=[welfare_member.pk]), secure=True)
        profile_ids = re.findall(r'\bid="([^"]+)"', profile_page.content.decode())
        self.assertEqual(len(profile_ids), len(set(profile_ids)), "Member 360 page must not repeat form field IDs.")
        member_page = self.client.get(member_url, secure=True)
        self.assertEqual(member_page.status_code, 200)
        self.assertContains(member_page, 'id="member-entry-drawer"')
        self.assertContains(member_page, "data-auto-open")
        member_post = self.client.post(
            member_url,
            {
                "member_id": welfare_member.member_id,
                "full_name": "Drawer Edit Member Updated",
                "phone_number": "0712111222",
                "is_welfare_member": "on",
                "tier": self.tier.pk,
                "join_date": "2020-01-01",
                "status": "Active",
                "pastoral_override": "None",
                "override_reason": "",
                "notes": "",
                "ministry_department": "Choir & Praise",
                "date_of_birth": "",
                "marital_status": "",
                "baptism_status": "Unknown",
                "residential_area": "Kasarani",
                "emergency_contact_name": "",
                "emergency_contact_phone": "",
            },
            HTTP_HX_REQUEST="true", secure=True,
        )
        self.assertEqual(member_post.status_code, 204)
        welfare_member.refresh_from_db()
        self.assertEqual(welfare_member.full_name, "Drawer Edit Member Updated")
        self.assertTrue(AuditLog.objects.filter(model_name="Member", object_id=str(welfare_member.pk), action="UPDATE").exists())

        dependant_url = reverse("core:dependants") + f"?edit={dependant.pk}"
        dependant_page = self.client.get(dependant_url, secure=True)
        self.assertContains(dependant_page, 'id="dependant-entry-drawer"')
        self.assertContains(dependant_page, "data-auto-open")
        dependant_post = self.client.post(
            dependant_url,
            {
                "dependant_id": dependant.dependant_id,
                "member": welfare_member.pk,
                "dependant_name": "Updated Child Name",
                "relationship": "Child",
                "date_added": "2022-06-01",
                "notes": "Updated record",
            },
            HTTP_HX_REQUEST="true", secure=True,
        )
        self.assertEqual(dependant_post.status_code, 204)
        dependant.refresh_from_db()
        self.assertEqual(dependant.dependant_name, "Updated Child Name")
        self.assertTrue(AuditLog.objects.filter(model_name="Dependant", object_id=str(dependant.pk), action="UPDATE").exists())

    def test_legacy_edit_endpoints_enforce_member_management_rbac(self):
        welfare_member = Member.objects.create(
            member_id="OPS-WLF-003", full_name="Restricted Edit Member", is_welfare_member=True, tier=self.tier,
        )
        dependant = Dependant.objects.create(
            member=welfare_member, dependant_name="Restricted Edit Child", relationship="Child",
        )
        self.client.force_login(self.pastor)
        self.assertEqual(self.client.get(reverse("core:member_edit", args=[welfare_member.pk]), secure=True).status_code, 403)
        self.assertEqual(self.client.get(reverse("core:dependant_edit", args=[dependant.pk]), secure=True).status_code, 403)

    def test_home_hub_surfaces_birthdays_events_and_pending_visitors(self):
        event = ChurchAnnouncementEvent.objects.create(
            title="Midweek Fellowship", event_type="Fellowship / Ministry",
            event_date=date.today() + timedelta(days=5), venue="Sanctuary",
        )
        visitor = VisitorRecord.objects.create(full_name="Pending Follow-up Visitor")
        self.client.force_login(self.admin)
        response = self.client.get(reverse("core:home"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, event.title)
        self.assertContains(response, self.member.full_name)
        self.assertContains(response, visitor.full_name)

    def test_asset_register_excel_export_is_readable(self):
        asset = ChurchAsset.objects.create(
            name="Yamaha Mixer", category=ChurchAsset.Category.SOUND, quantity=1,
            estimated_value_kes=Decimal("85000.00"), location_or_custodian="Media desk",
        )
        self.client.force_login(self.treasurer)
        response = self.client.get(reverse("core:assets_export"), secure=True)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response["Content-Type"], "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
        workbook = openpyxl.load_workbook(BytesIO(response.content), data_only=False)
        self.assertEqual(workbook["Church Assets"]["B2"].value, asset.name)
        self.assertEqual(workbook["Church Assets"]["G2"].value, 85000.0)

