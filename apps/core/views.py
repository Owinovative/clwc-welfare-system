"""Core views: Login/Logout, Healthcheck, Dual-Fund Home, Member/Congregant Directory, Dependants & Audit Trail."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth import login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.staticfiles.storage import staticfiles_storage
from django.core.exceptions import PermissionDenied
from django.db.models import Count, Q, Sum
from django.http import HttpResponse, HttpResponseRedirect, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST
from django.utils import timezone

from apps.sunday.services import compute_sunday_maintenance_dashboard
from apps.sunday.models import ChurchProject
from apps.welfare.models import WelfareTier, ensure_welfare_defaults
from apps.welfare.services import compute_welfare_dashboard_snapshot

from .pagination import has_active_filters, is_htmx_fragment, paginate, redirect_after_form, render_form_error
from .audit import diff_snapshots, record_audit_log, snapshot_instance
from .forms import (
    DependantForm,
    EmailOrUsernameLoginForm,
    MemberForm,
    PastoralOverrideForm,
    StaffAccountForm,
)
from .models import AuditLog, ChurchAnnouncementEvent, ChurchProfile, Dependant, Member, RoleChoices, UserProfile, VisitorRecord
from .permissions import (
    can_manage_finances,
    can_manage_members,
    can_manage_pastoral_override,
    can_manage_sunday_services,
    role_required,
)

MEMBER_AUDIT_FIELDS = [
    "member_id",
    "full_name",
    "phone_number",
    "is_welfare_member",
    "tier",
    "join_date",
    "status",
    "pastoral_override",
    "override_reason",
    "ministry_department",
    "date_of_birth",
    "marital_status",
    "baptism_status",
    "residential_area",
    "emergency_contact_name",
    "emergency_contact_phone",
]


def healthz_view(request) -> JsonResponse:
    """Lightweight Render Free Tier healthcheck endpoint."""
    return JsonResponse({"status": "ok", "service": "clwc"})


def favicon_view(request) -> HttpResponseRedirect:
    return HttpResponseRedirect(staticfiles_storage.url("images/clwc-logo.jpeg"))


def login_view(request) -> HttpResponse:
    if request.user.is_authenticated:
        return redirect("core:home")
    form = EmailOrUsernameLoginForm(request, data=request.POST or None)
    if request.method == "POST" and form.is_valid():
        user = form.get_user()
        login(request, user)
        next_url = request.GET.get("next") or request.POST.get("next")
        if next_url and next_url.startswith("/"):
            return redirect(next_url)
        return redirect("core:home")
    return render(request, "core/login.html", {"form": form})


@require_POST
def logout_view(request) -> HttpResponse:
    logout(request)
    return redirect("core:login")


@login_required
def home_view(request) -> HttpResponse:
    """Executive launcher showing both strictly ring-fenced church funds side-by-side."""
    ensure_welfare_defaults()
    welfare_snap = compute_welfare_dashboard_snapshot()
    sunday_snap = compute_sunday_maintenance_dashboard()
    recent_logs = list(AuditLog.objects.select_related("user").all()[:8])
    today = timezone.localdate()
    birthdays = list(Member.objects.filter(date_of_birth__month=today.month, status=Member.Status.ACTIVE).order_by("date_of_birth", "full_name")[:8])
    upcoming_events = list(ChurchAnnouncementEvent.objects.filter(is_active=True, event_date__gte=today).order_by("event_date", "start_time")[:6])
    pending_visitors = list(VisitorRecord.objects.exclude(follow_up_status__in=[VisitorRecord.FollowUpStatus.JOINED, VisitorRecord.FollowUpStatus.RELOCATED]).order_by("visit_date")[:6])
    active_projects = list(ChurchProject.objects.filter(status=ChurchProject.Status.ACTIVE).order_by("target_date", "name")[:4])
    for project in active_projects:
        project.raised = project.contributions.filter(is_voided=False).aggregate(total=Sum("amount_kes"))["total"] or 0
    return render(
        request,
        "core/home.html",
        {
            "active_nav": "home",
            "fund_context": "SHARED",
            "welfare": welfare_snap,
            "sunday": sunday_snap,
            "recent_logs": recent_logs,
            "upcoming_events": upcoming_events,
            "birthdays": birthdays,
            "pending_visitors": pending_visitors,
            "active_projects": active_projects,
            "can_record_finances": can_manage_finances(request.user),
            "can_record_services": can_manage_sunday_services(request.user),
            "can_manage_members": can_manage_members(request.user),
            "church_profile": ChurchProfile.load(),
        },
    )


@login_required
def member_list_view(request) -> HttpResponse:
    """Member & Congregant Directory (`02_Members` + General Church Congregants)."""
    ensure_welfare_defaults()
    allow_edit = can_manage_members(request.user)
    allow_override = can_manage_pastoral_override(request.user)
    editing = get_object_or_404(Member, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None

    if request.method == "POST":
        if not allow_edit:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Your role is not authorized to add members.")
        before = snapshot_instance(editing, MEMBER_AUDIT_FIELDS) if editing else None
        form = MemberForm(request.POST, instance=editing, allow_override_edit=allow_override)
        if form.is_valid():
            member = form.save()
            changes = diff_snapshots(before, snapshot_instance(member, MEMBER_AUDIT_FIELDS)) if before else snapshot_instance(member, MEMBER_AUDIT_FIELDS)
            record_audit_log(
                user=request.user,
                action="UPDATE" if editing else "CREATE",
                instance=member,
                fund_pillar=AuditLog.FundPillar.WELFARE if member.is_welfare_member else AuditLog.FundPillar.SUNDAY,
                changes=changes,
                request=request,
            )
            messages.success(request, f"{'Updated' if editing else 'Registered'} {member.full_name} ({member.member_id}).")
            return redirect_after_form(request, "core:members")
    else:
        form = MemberForm(instance=editing, allow_override_edit=allow_override)

    q = (request.GET.get("q") or "").strip()
    scope = (request.GET.get("scope") or "all").strip()
    tier_filter = (request.GET.get("tier") or "").strip()
    status_filter = (request.GET.get("status") or "").strip()

    qs = Member.objects.select_related("tier").annotate(
        dep_count=Count("dependants", distinct=True),
    )
    if scope == "welfare":
        qs = qs.filter(is_welfare_member=True)
    elif scope == "congregant":
        qs = qs.filter(is_welfare_member=False)
    if tier_filter:
        qs = qs.filter(tier__name=tier_filter)
    if status_filter:
        qs = qs.filter(status=status_filter)
    if q:
        qs = qs.filter(
            Q(full_name__icontains=q)
            | Q(member_id__icontains=q)
            | Q(phone_number__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("member_id", "full_name"))
    members = page_obj.object_list

    # Duplicate phone number detection across the entire directory for visual warning badges
    dup_phones = set(
        Member.objects.exclude(phone_number="")
        .values("phone_number")
        .annotate(c=Count("id"))
        .filter(c__gt=1)
        .values_list("phone_number", flat=True)
    )
    missing_reason_count = Member.objects.filter(
        is_welfare_member=True,
        pastoral_override=Member.PastoralOverride.FORCE_ELIGIBLE,
        override_reason="",
    ).count()

    stats = {
        "total_all": Member.objects.count(),
        "welfare_active": Member.objects.filter(is_welfare_member=True, status=Member.Status.ACTIVE).count(),
        "welfare_inactive_suspended": Member.objects.filter(is_welfare_member=True).exclude(status=Member.Status.ACTIVE).count(),
        "general_congregants": Member.objects.filter(is_welfare_member=False).count(),
        "pastoral_overrides": Member.objects.filter(
            is_welfare_member=True,
            pastoral_override=Member.PastoralOverride.FORCE_ELIGIBLE,
        ).count(),
    }

    ctx = {
        "active_nav": "members",
        "fund_context": "SHARED",
        "members": members,
        "form": form,
        "editing": editing,
        "tiers": WelfareTier.objects.all(),
        "dup_phones": dup_phones,
        "missing_reason_count": missing_reason_count,
        "stats": stats,
        "q": q,
        "scope": scope,
        "tier_filter": tier_filter,
        "status_filter": status_filter,
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "core/members.html", ctx, "member-entry-form")
    if is_htmx_fragment(request):
        return render(request, "core/partials/member_table.html", ctx)
    return render(request, "core/members.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.SECRETARY)
def member_edit_view(request, pk: int) -> HttpResponse:
    if not can_manage_members(request.user):
        raise PermissionDenied("Your role cannot edit directory records.")
    member = get_object_or_404(Member, pk=pk)
    allow_override = can_manage_pastoral_override(request.user)
    before = snapshot_instance(member, MEMBER_AUDIT_FIELDS)
    old_status = member.status

    form = MemberForm(request.POST or None, instance=member, allow_override_edit=allow_override)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        after = snapshot_instance(updated, MEMBER_AUDIT_FIELDS)
        diff = diff_snapshots(before, after)
        if diff:
            action = "STATUS_CHANGE" if updated.status != old_status else "UPDATE"
            record_audit_log(
                user=request.user,
                action=action,
                instance=updated,
                fund_pillar=AuditLog.FundPillar.WELFARE if updated.is_welfare_member else AuditLog.FundPillar.SUNDAY,
                changes=diff,
                request=request,
            )
        messages.success(request, f"Updated directory record for {updated.full_name}.")
        return redirect("core:members")

    return render(
        request,
        "core/member_edit.html",
        {
            "active_nav": "members",
            "fund_context": "SHARED",
            "member": member,
            "form": form,
        },
    )


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.PASTOR_COMMITTEE)
def member_override_view(request, pk: int) -> HttpResponse:
    """Dedicated Pastoral Eligibility Override view for Pastor / Committee & Super Admin."""
    member = get_object_or_404(Member, pk=pk, is_welfare_member=True)
    before = snapshot_instance(member, ["pastoral_override", "override_reason"])

    form = PastoralOverrideForm(request.POST or None, instance=member)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        after = snapshot_instance(updated, ["pastoral_override", "override_reason"])
        diff = diff_snapshots(before, after)
        if diff:
            record_audit_log(
                user=request.user,
                action="OVERRIDE_CHANGE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=diff,
                request=request,
            )
        messages.success(
            request,
            f"Updated pastoral eligibility override for {updated.full_name} ({updated.pastoral_override}).",
        )
        return redirect("core:members")

    return render(
        request,
        "core/member_override.html",
        {
            "active_nav": "members",
            "fund_context": "WELFARE",
            "member": member,
            "form": form,
        },
    )


@login_required
def dependant_list_view(request) -> HttpResponse:
    """Dependants Registry (`03_Dependants`)."""
    ensure_welfare_defaults()
    allow_edit = can_manage_members(request.user)
    editing = get_object_or_404(Dependant, pk=request.GET.get("edit")) if request.GET.get("edit", "").isdigit() else None

    if request.method == "POST":
        if not allow_edit:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Your role is not authorized to add dependants.")
        before = snapshot_instance(editing, ["dependant_id", "member", "dependant_name", "relationship", "date_added", "notes"]) if editing else None
        form = DependantForm(request.POST, instance=editing)
        if form.is_valid():
            dep = form.save()
            record_audit_log(
                user=request.user,
                action="UPDATE" if editing else "CREATE",
                instance=dep,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=(diff_snapshots(before, snapshot_instance(dep, ["dependant_id", "member", "dependant_name", "relationship", "date_added", "notes"])) if before else snapshot_instance(dep, ["dependant_id", "member", "dependant_name", "relationship", "date_added", "notes"])),
                request=request,
            )
            messages.success(request, f"{'Updated' if editing else 'Added'} covered dependant {dep.dependant_name} ({dep.dependant_id}).")
            return redirect_after_form(request, "core:dependants")
    else:
        form = DependantForm(instance=editing)

    q = (request.GET.get("q") or "").strip()
    rel_filter = (request.GET.get("relationship") or "").strip()
    qs = Dependant.objects.select_related("member", "member__tier")
    if rel_filter:
        qs = qs.filter(relationship=rel_filter)
    if q:
        qs = qs.filter(
            Q(dependant_name__icontains=q)
            | Q(dependant_id__icontains=q)
            | Q(member__full_name__icontains=q)
            | Q(member__member_id__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("dependant_id"))
    dependants = page_obj.object_list
    stats = {
        "total": Dependant.objects.count(),
        "spouses": Dependant.objects.filter(relationship="Spouse").count(),
        "children": Dependant.objects.filter(relationship="Child").count(),
        "parents_other": Dependant.objects.exclude(relationship__in=["Spouse", "Child"]).count(),
    }

    ctx = {
        "active_nav": "dependants",
        "fund_context": "WELFARE",
        "dependants": dependants,
        "form": form,
        "editing": editing,
        "stats": stats,
        "q": q,
        "rel_filter": rel_filter,
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "core/dependants.html", ctx, "dependant-entry-form")
    if is_htmx_fragment(request):
        return render(request, "core/partials/dependant_table.html", ctx)
    return render(request, "core/dependants.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.SECRETARY)
def dependant_edit_view(request, pk: int) -> HttpResponse:
    if not can_manage_members(request.user):
        raise PermissionDenied("Your role cannot edit directory records.")
    dep = get_object_or_404(Dependant, pk=pk)
    fields = ["dependant_id", "member", "dependant_name", "relationship", "date_added", "notes"]
    before = snapshot_instance(dep, fields)
    form = DependantForm(request.POST or None, instance=dep)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        diff = diff_snapshots(before, snapshot_instance(updated, fields))
        if diff:
            record_audit_log(
                user=request.user,
                action="UPDATE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=diff,
                request=request,
            )
        messages.success(request, f"Updated dependant {updated.dependant_name}.")
        return redirect("core:dependants")
    return render(
        request,
        "core/dependant_edit.html",
        {"active_nav": "dependants", "fund_context": "WELFARE", "dependant": dep, "form": form},
    )


@login_required
def audit_log_view(request) -> HttpResponse:
    """Immutable Audit Trail & Governance User Role Directory."""
    is_super = request.user.is_superuser or (
        hasattr(request.user, "profile") and request.user.profile.effective_role == RoleChoices.SUPER_ADMIN
    )
    staff_form = StaffAccountForm(request.POST or None) if (is_super and request.method == "POST") else StaffAccountForm()

    if request.method == "POST":
        if not is_super:
            from django.core.exceptions import PermissionDenied

            raise PermissionDenied("Only Super Admins can provision staff accounts.")
        if staff_form.is_valid():
            new_user = staff_form.save()
            record_audit_log(
                user=request.user,
                action="CREATE_STAFF_USER",
                instance=new_user,
                fund_pillar=AuditLog.FundPillar.SHARED,
                changes={"username": new_user.username, "role": new_user.profile.role},
                request=request,
            )
            messages.success(request, f"Created staff user '{new_user.username}' with role {new_user.profile.role}.")
            return redirect_after_form(request, "core:audit_logs")

    pillar = (request.GET.get("pillar") or "").strip()
    q = (request.GET.get("q") or "").strip()
    logs_qs = AuditLog.objects.select_related("user").all()
    if pillar:
        logs_qs = logs_qs.filter(fund_pillar=pillar)
    if q:
        logs_qs = logs_qs.filter(
            Q(username_snapshot__icontains=q)
            | Q(model_name__icontains=q)
            | Q(object_repr__icontains=q)
            | Q(action__icontains=q)
        )

    page_obj, per_page = paginate(request, logs_qs)
    profiles = list(UserProfile.objects.select_related("user").all())
    ctx = {
            "active_nav": "audit_logs",
            "fund_context": "SHARED",
            "logs": page_obj.object_list,
            "profiles": profiles,
            "is_super": is_super,
            "staff_form": staff_form,
            "pillar": pillar,
            "q": q,
            "page_obj": page_obj,
            "per_page": per_page,
            "filters_active": has_active_filters(request),
        }
    if request.method == "POST" and staff_form.errors:
        return render_form_error(request, "core/audit_logs.html", ctx, "staff-entry-form")
    if is_htmx_fragment(request):
        return render(request, "core/partials/audit_table.html", ctx)
    return render(request, "core/audit_logs.html", ctx)
