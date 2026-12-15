"""Single-church directory, visitor, asset, care, calendar and profile workflows."""

from __future__ import annotations

from decimal import Decimal

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from io import BytesIO
from openpyxl import Workbook
from openpyxl.styles import Font, PatternFill

from apps.sunday.models import TitheRecord
from apps.welfare.services import compute_single_member_eligibility
from apps.welfare.models import WelfareSettings

from .audit import record_audit_log, snapshot_instance
from .models import (
    AuditLog, ChurchAnnouncementEvent, ChurchAsset, ChurchProfile, Dependant, Member,
    PastoralCareRecord, RoleChoices, VisitorRecord,
)
from .pagination import has_active_filters, is_htmx_fragment, paginate, redirect_after_form, render_form_error
from .permissions import can_manage_finances, can_manage_members, can_manage_pastoral_override, can_manage_settings, get_user_role, role_required
from .forms import ChurchAnnouncementEventForm, ChurchAssetForm, ChurchProfileForm, DependantForm, MemberForm, PastoralCareForm, VisitorRecordForm


def _actor(user):
    return user.get_full_name() or user.get_username()


def _audit(request, action, obj, before=None, fields=None, pillar=AuditLog.FundPillar.SHARED):
    after = snapshot_instance(obj, fields or [])
    changes = {key: {"from": (before or {}).get(key), "to": value} for key, value in after.items() if (before or {}).get(key) != value}
    record_audit_log(user=request.user, action=action, instance=obj, fund_pillar=pillar, changes=changes or after, request=request)


@login_required
def member_profile_view(request, pk: int):
    member = get_object_or_404(Member.objects.select_related("tier").prefetch_related("dependants"), pk=pk)
    allow_edit = can_manage_members(request.user)
    member_form = MemberForm(instance=member, allow_override_edit=can_manage_pastoral_override(request.user))
    dependant_form = DependantForm(initial={"member": member}) if member.is_welfare_member else None
    member_form.fields["notes"].widget.attrs["id"] = "id_profile_member_notes"
    if dependant_form:
        dependant_form.fields["notes"].widget.attrs["id"] = "id_profile_dependant_notes"
    if request.method == "POST":
        if not allow_edit:
            raise PermissionDenied("Your role cannot edit directory records.")
        if request.POST.get("action") == "add_dependant":
            if not member.is_welfare_member:
                raise PermissionDenied("Dependants can only be linked to welfare members.")
            dependant_form = DependantForm(request.POST)
            dependant_form.fields["notes"].widget.attrs["id"] = "id_profile_dependant_notes"
            if dependant_form.is_valid():
                dependant = dependant_form.save(commit=False)
                dependant.member = member
                dependant.save()
                _audit(request, "CREATE", dependant, fields=["dependant_id", "member", "dependant_name", "relationship", "date_added"])
                messages.success(request, f"Added dependant {dependant.dependant_name}.")
                return redirect("core:member_profile", pk=member.pk)
        else:
            fields = ["member_id", "full_name", "phone_number", "is_welfare_member", "tier", "join_date", "status", "pastoral_override", "override_reason", "notes", "ministry_department", "date_of_birth", "marital_status", "baptism_status", "residential_area", "emergency_contact_name", "emergency_contact_phone"]
            before = snapshot_instance(member, fields)
            member_form = MemberForm(request.POST, instance=member, allow_override_edit=can_manage_pastoral_override(request.user))
            if member_form.is_valid():
                updated = member_form.save()
                _audit(request, "UPDATE", updated, before, fields, AuditLog.FundPillar.WELFARE if updated.is_welfare_member else AuditLog.FundPillar.SUNDAY)
                messages.success(request, f"Updated {updated.full_name}.")
                return redirect("core:member_profile", pk=member.pk)
    eligibility = compute_single_member_eligibility(member) if member.is_welfare_member else None
    show_tithes = get_user_role(request.user) in {RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.PASTOR_COMMITTEE}
    tithes = TitheRecord.objects.filter(member=member, is_voided=False).order_by("-service_date", "-id")[:5] if show_tithes else []
    tithe_ytd = TitheRecord.objects.filter(member=member, is_voided=False, service_date__year=timezone.localdate().year).aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00") if show_tithes else Decimal("0.00")
    pledges = member.project_pledges.filter(project__status="Active").select_related("project").all()[:5]
    for pledge in pledges:
        paid = pledge.contributions.filter(is_voided=False).aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
        pledge.remaining_kes = max(Decimal("0.00"), pledge.pledged_amount_kes - paid)
    return render(request, "core/member_profile.html", {
        "active_nav": "members", "fund_context": "SHARED", "member": member,
        "eligibility": eligibility, "show_tithes": show_tithes, "recent_tithes": tithes,
        "tithe_ytd": tithe_ytd, "pledges": pledges,
        "probation_months": WelfareSettings.load().probation_months,
        "allow_edit": allow_edit, "member_form": member_form, "dependant_form": dependant_form,
    })


@login_required
def church_settings_view(request):
    if not can_manage_settings(request.user):
        raise PermissionDenied("Only Super Admins and Treasurers can edit Church Settings.")
    profile = ChurchProfile.load()
    before = snapshot_instance(profile, [f.name for f in profile._meta.fields if f.name not in {"id", "updated_at"}])
    form = ChurchProfileForm(request.POST or None, instance=profile)
    if request.method == "POST" and form.is_valid():
        obj = form.save()
        _audit(request, "UPDATE", obj, before, list(before))
        messages.success(request, "Church profile updated.")
        return redirect_after_form(request, "core:church_settings")
    ctx = {"active_nav": "church_settings", "fund_context": "SHARED", "title": "Church settings", "form": form, "profile": profile}
    if request.method == "POST" and form.errors:
        return render_form_error(request, "core/operations_form.html", ctx, "operations-entry-form")
    return render(request, "core/operations_form.html", ctx)


@login_required
def visitors_view(request):
    can_edit = can_manage_members(request.user)
    editing = get_object_or_404(VisitorRecord, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    if request.method == "POST":
        if not can_edit:
            raise PermissionDenied("Your role cannot change visitor records.")
        if request.POST.get("action") == "convert":
            visitor = get_object_or_404(VisitorRecord, pk=request.POST.get("visitor_id"))
            if not visitor.linked_member_id:
                member = Member.objects.filter(full_name__iexact=visitor.full_name).first()
                if member is None:
                    member = Member(full_name=visitor.full_name, phone_number=visitor.phone_number, is_welfare_member=False, residential_area=visitor.residential_area)
                    member.full_clean(); member.save()
                visitor.linked_member = member
                visitor.follow_up_status = VisitorRecord.FollowUpStatus.JOINED
                visitor.save(update_fields=["linked_member", "follow_up_status", "updated_at"])
                _audit(request, "CONVERT_VISITOR", member, fields=["member_id", "full_name", "phone_number"])
                _audit(request, "LINK_MEMBER", visitor, fields=["full_name", "linked_member", "follow_up_status"])
                messages.success(request, f"Added {member.full_name} to the congregation directory.")
            return redirect("core:visitors")
        form = VisitorRecordForm(request.POST, instance=editing)
        if form.is_valid():
            obj = form.save()
            _audit(request, "UPDATE" if editing else "CREATE", obj, fields=["visit_date", "full_name", "phone_number", "residential_area", "invited_by", "follow_up_status", "assigned_to"])
            messages.success(request, "Visitor record saved.")
            return redirect_after_form(request, "core:visitors")
    else:
        form = VisitorRecordForm(instance=editing)
    qs = VisitorRecord.objects.select_related("linked_member")
    status = request.GET.get("status", "").strip()
    q = request.GET.get("q", "").strip()
    if status: qs = qs.filter(follow_up_status=status)
    if q: qs = qs.filter(Q(full_name__icontains=q) | Q(phone_number__icontains=q) | Q(residential_area__icontains=q))
    page_obj, per_page = paginate(request, qs)
    ctx = {"active_nav": "visitors", "fund_context": "SHARED", "title": "Visitors & follow-up", "form": form, "editing": editing, "records": page_obj.object_list, "page_obj": page_obj, "per_page": per_page, "q": q, "status": status, "can_edit": can_edit, "filters_active": has_active_filters(request), "church_profile": ChurchProfile.load(), "status_choices": VisitorRecord.FollowUpStatus.choices}
    if request.method == "POST" and form.errors: return render_form_error(request, "core/operations_list.html", ctx, "operations-entry-form")
    return render(request, "core/partials/operations_table.html" if is_htmx_fragment(request) else "core/operations_list.html", ctx)


@login_required
def assets_view(request):
    can_edit = can_manage_finances(request.user)
    editing = get_object_or_404(ChurchAsset, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    form = ChurchAssetForm(request.POST or None, instance=editing)
    if request.method == "POST":
        if not can_edit: raise PermissionDenied("Only Super Admins and Treasurers can manage the asset register.")
        if form.is_valid():
            obj = form.save(); _audit(request, "UPDATE" if editing else "CREATE", obj, fields=["name", "category", "quantity", "condition", "estimated_value_kes", "location_or_custodian"])
            messages.success(request, "Asset record saved."); return redirect_after_form(request, "core:assets")
    qs = ChurchAsset.objects.all(); category = request.GET.get("category", ""); condition = request.GET.get("condition", ""); q = request.GET.get("q", "").strip()
    if category: qs = qs.filter(category=category)
    if condition: qs = qs.filter(condition=condition)
    if q: qs = qs.filter(Q(name__icontains=q) | Q(asset_code__icontains=q) | Q(location_or_custodian__icontains=q))
    page_obj, per_page = paginate(request, qs)
    ctx = {"active_nav": "assets", "fund_context": "SHARED", "title": "Church assets", "form": form, "editing": editing, "records": page_obj.object_list, "page_obj": page_obj, "per_page": per_page, "q": q, "filters_active": has_active_filters(request), "can_edit": can_edit, "category": category, "condition": condition, "asset_categories": ChurchAsset.Category.choices, "asset_conditions": ChurchAsset.Condition.choices, "total_count": ChurchAsset.objects.exclude(condition="Disposed").aggregate(total=Sum("quantity"))["total"] or 0, "total_value": ChurchAsset.objects.exclude(condition="Disposed").aggregate(total=Sum("estimated_value_kes"))["total"] or 0, "repair_count": ChurchAsset.objects.filter(condition__in=["Needs Repair", "Out of Service"]).count()}
    if request.method == "POST" and form.errors: return render_form_error(request, "core/operations_list.html", ctx, "operations-entry-form")
    return render(request, "core/partials/operations_table.html" if is_htmx_fragment(request) else "core/operations_list.html", ctx)


@login_required
def assets_excel_view(request):
    if not can_manage_finances(request.user):
        raise PermissionDenied("Only Super Admins and Treasurers can export the church asset register.")
    workbook = Workbook()
    sheet = workbook.active
    sheet.title = "Church Assets"
    sheet.append(["Asset code", "Name", "Category", "Quantity", "Condition", "Purchase date", "Estimated value (KES)", "Location / custodian", "Serial / notes"])
    for cell in sheet[1]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1E3A5F")
    for asset in ChurchAsset.objects.all().order_by("asset_code"):
        sheet.append([asset.asset_code, asset.name, asset.category, asset.quantity, asset.condition, asset.purchase_date, float(asset.estimated_value_kes), asset.location_or_custodian, asset.serial_or_notes])
    for column in sheet.columns:
        sheet.column_dimensions[column[0].column_letter].width = min(32, max(14, max(len(str(cell.value or "")) for cell in column) + 2))
    output = BytesIO(); workbook.save(output)
    response = HttpResponse(output.getvalue(), content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="CLWC_Church_Assets.xlsx"'
    return response


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.PASTOR_COMMITTEE)
def pastoral_care_view(request):
    editing = get_object_or_404(PastoralCareRecord, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    form = PastoralCareForm(request.POST or None, instance=editing)
    if request.method == "POST":
        if form.is_valid():
            obj = form.save(); _audit(request, "UPDATE" if editing else "CREATE", obj, fields=["member", "person_name", "care_type", "summary", "assigned_to", "follow_up_date", "status", "is_confidential"])
            messages.success(request, "Pastoral care record saved."); return redirect_after_form(request, "core:pastoral_care")
    qs = PastoralCareRecord.objects.select_related("member")
    status = request.GET.get("status", ""); q = request.GET.get("q", "").strip()
    if status: qs = qs.filter(status=status)
    if q: qs = qs.filter(Q(person_name__icontains=q) | Q(member__full_name__icontains=q) | Q(care_type__icontains=q))
    page_obj, per_page = paginate(request, qs.distinct())
    ctx = {"active_nav": "pastoral_care", "fund_context": "SHARED", "title": "Pastoral care", "form": form, "editing": editing, "records": page_obj.object_list, "page_obj": page_obj, "per_page": per_page, "q": q, "status": status, "status_choices": PastoralCareRecord.Status.choices, "can_edit": True, "filters_active": has_active_filters(request)}
    if request.method == "POST" and form.errors: return render_form_error(request, "core/operations_list.html", ctx, "operations-entry-form")
    return render(request, "core/partials/operations_table.html" if is_htmx_fragment(request) else "core/operations_list.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.SECRETARY)
def events_view(request):
    editing = get_object_or_404(ChurchAnnouncementEvent, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None
    form = ChurchAnnouncementEventForm(request.POST or None, instance=editing, initial={"venue": ChurchProfile.load().sanctuary_location} if not editing else None)
    if request.method == "POST" and form.is_valid():
        obj = form.save(commit=False)
        if not obj.venue:
            obj.venue = ChurchProfile.load().sanctuary_location
        obj.save(); _audit(request, "UPDATE" if editing else "CREATE", obj, fields=["title", "event_type", "event_date", "venue", "coordinator", "is_active"])
        messages.success(request, "Church calendar entry saved."); return redirect_after_form(request, "core:events")
    qs = ChurchAnnouncementEvent.objects.filter(is_active=True)
    event_type = request.GET.get("event_type", "")
    if event_type: qs = qs.filter(event_type=event_type)
    q = request.GET.get("q", "").strip()
    if q: qs = qs.filter(Q(title__icontains=q) | Q(event_type__icontains=q) | Q(venue__icontains=q))
    page_obj, per_page = paginate(request, qs)
    ctx = {"active_nav": "events", "fund_context": "SHARED", "title": "Events & announcements", "form": form, "editing": editing, "records": page_obj.object_list, "page_obj": page_obj, "per_page": per_page, "q": q, "event_type": event_type, "event_type_choices": ChurchAnnouncementEvent.EVENT_TYPES, "can_edit": True, "filters_active": has_active_filters(request)}
    if request.method == "POST" and form.errors: return render_form_error(request, "core/operations_list.html", ctx, "operations-entry-form")
    return render(request, "core/partials/operations_table.html" if is_htmx_fragment(request) else "core/operations_list.html", ctx)
