"""Project stewardship and Sunday closure workflows."""

from decimal import Decimal
from datetime import date

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q, Sum
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.audit import record_audit_log, snapshot_instance
from apps.core.models import AuditLog, ChurchProfile, RoleChoices
from apps.core.pagination import has_active_filters, is_htmx_fragment, paginate, redirect_after_form, render_form_error
from apps.core.permissions import can_manage_finances, can_manage_sunday_services, role_required

from .forms import ChurchProjectForm, ProjectContributionForm, ProjectPledgeForm
from .models import ChurchMaintenanceExpense, ChurchProject, ProjectContribution, ProjectPledge, SundayServiceOffering, TitheRecord


def _actor(user):
    return user.get_full_name() or user.get_username()


@login_required
def projects_view(request):
    allow_edit = can_manage_finances(request.user)
    form = ChurchProjectForm(request.POST or None)
    if request.method == "POST":
        if not allow_edit: raise PermissionDenied("Only Super Admins and Treasurers can manage church projects.")
        if form.is_valid():
            project = form.save()
            record_audit_log(user=request.user, action="CREATE", instance=project, fund_pillar=AuditLog.FundPillar.SUNDAY, changes=snapshot_instance(project, ["code", "name", "target_amount_kes", "status"]), request=request)
            messages.success(request, f"Created project {project.code}.")
            return redirect_after_form(request, "sunday:projects")
    q = request.GET.get("q", "").strip()
    status = request.GET.get("status", "").strip()
    qs = ChurchProject.objects.all()
    if status: qs = qs.filter(status=status)
    if q: qs = qs.filter(Q(name__icontains=q) | Q(code__icontains=q) | Q(lead_coordinator__icontains=q))
    page_obj, per_page = paginate(request, qs)
    for project in page_obj.object_list:
        project.raised = project.contributions.filter(is_voided=False).aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    ctx = {"active_nav": "sunday_projects", "fund_context": "SUNDAY", "title": "Projects & pledges", "form": form, "projects": page_obj.object_list, "page_obj": page_obj, "per_page": per_page, "q": q, "status": status, "status_choices": ChurchProject.Status.choices, "can_edit": allow_edit, "filters_active": has_active_filters(request)}
    if request.method == "POST" and form.errors: return render_form_error(request, "sunday/projects.html", ctx, "project-entry-form")
    return render(request, "sunday/partials/project_table.html" if is_htmx_fragment(request) else "sunday/projects.html", ctx)


@login_required
def project_detail_view(request, pk: int):
    project = get_object_or_404(ChurchProject, pk=pk)
    allow_edit = can_manage_finances(request.user)
    pledge_form = ProjectPledgeForm(initial={"project": project})
    contribution_form = ProjectContributionForm(initial={"project": project}, default_recorder=_actor(request.user))
    if request.method == "POST":
        if not allow_edit: raise PermissionDenied("Only Super Admins and Treasurers can record project pledges or gifts.")
        kind = request.POST.get("form_kind")
        if kind == "pledge":
            pledge_form = ProjectPledgeForm(request.POST)
            if pledge_form.is_valid():
                pledge = pledge_form.save()
                record_audit_log(user=request.user, action="CREATE", instance=pledge, fund_pillar=AuditLog.FundPillar.SUNDAY, changes=snapshot_instance(pledge, ["project", "member", "donor_name", "pledged_amount_kes"]), request=request)
                messages.success(request, "Project pledge recorded.")
                return redirect_after_form(request, "sunday:project_detail", pk=project.pk)
        elif kind == "contribution":
            contribution_form = ProjectContributionForm(request.POST, default_recorder=_actor(request.user))
            if contribution_form.is_valid():
                gift = contribution_form.save()
                record_audit_log(user=request.user, action="CREATE", instance=gift, fund_pillar=AuditLog.FundPillar.SUNDAY, changes=snapshot_instance(gift, ["receipt_no", "project", "pledge", "member", "donor_name", "payment_date", "amount_kes", "transaction_ref"]), request=request)
                messages.success(request, f"Recorded project gift {gift.receipt_no}.")
                return redirect_after_form(request, "sunday:project_detail", pk=project.pk)
    q = request.GET.get("q", "").strip()
    show_voided = request.GET.get("show_voided") == "1" and allow_edit
    pledges = project.pledges.select_related("member")
    if q:
        pledges = pledges.filter(Q(member__full_name__icontains=q) | Q(donor_name__icontains=q) | Q(notes__icontains=q))
    contributions = project.contributions.select_related("member", "pledge")
    if not show_voided:
        contributions = contributions.filter(is_voided=False)
    if q:
        contributions = contributions.filter(Q(receipt_no__icontains=q) | Q(transaction_ref__icontains=q) | Q(member__full_name__icontains=q) | Q(donor_name__icontains=q))
    pledge_page, pledge_per_page = paginate(request, pledges, default=15)
    gift_page, gift_per_page = paginate(request, contributions, default=15)
    raised = project.contributions.filter(is_voided=False).aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    pledged = pledges.aggregate(total=Sum("pledged_amount_kes"))["total"] or Decimal("0.00")
    outstanding = Decimal("0.00")
    for pledge in pledges:
        paid = pledge.contributions.filter(is_voided=False).aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
        outstanding += max(Decimal("0.00"), pledge.pledged_amount_kes - paid)
    percent = min(100, int((raised / project.target_amount_kes * 100) if project.target_amount_kes else 0))
    context = {"active_nav": "sunday_projects", "fund_context": "SUNDAY", "project": project, "pledge_form": pledge_form, "contribution_form": contribution_form, "pledges": pledge_page.object_list, "pledge_page": pledge_page, "pledge_per_page": pledge_per_page, "contributions": gift_page.object_list, "gift_page": gift_page, "gift_per_page": gift_per_page, "raised": raised, "pledged": pledged, "outstanding": outstanding, "progress_percent": percent, "can_edit": allow_edit, "filters_active": has_active_filters(request), "show_voided": show_voided, "q": q}
    if is_htmx_fragment(request):
        return render(request, "sunday/partials/project_ledgers.html", context)
    if request.method == "POST" and pledge_form.errors:
        return render_form_error(request, "sunday/project_detail.html", context, "pledge-entry-form")
    if request.method == "POST" and contribution_form.errors:
        return render_form_error(request, "sunday/project_detail.html", context, "gift-entry-form")
    return render(request, "sunday/project_detail.html", context)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.SECRETARY)
def sunday_service_detail_view(request, service_date: str):
    try: service_day = date.fromisoformat(service_date)
    except ValueError: from django.http import Http404; raise Http404
    services = SundayServiceOffering.objects.filter(service_date=service_day, is_voided=False).order_by("service_type")
    tithes = TitheRecord.objects.filter(service_date=service_day, is_voided=False).select_related("member").order_by("member__full_name")
    cash_offerings = services.aggregate(total=Sum("cash_amount_kes"))["total"] or Decimal("0.00")
    digital_offerings = services.aggregate(total=Sum("mpesa_bank_amount_kes"))["total"] or Decimal("0.00")
    cash_tithes = tithes.filter(payment_method="Cash").aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    digital_tithes = tithes.exclude(payment_method="Cash").aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    context = {"active_nav": "sunday_offerings", "fund_context": "SUNDAY", "service_date": service_day, "services": services, "tithes": tithes, "cash_to_bank": cash_offerings + cash_tithes, "mpesa_bank_received": digital_offerings + digital_tithes, "cash_offerings": cash_offerings, "digital_offerings": digital_offerings}
    context["attendance_count"] = sum((row.attendance_count or 0) for row in services)
    return render(request, "sunday/service_detail.html", context)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def operations_pdf_view(request, kind: str, pk: int | None = None, service_date: str | None = None):
    from .operations_exports import project_report_pdf, sunday_banking_slip_pdf, maintenance_voucher_pdf
    if kind == "project":
        project = get_object_or_404(ChurchProject, pk=pk)
        payload = project_report_pdf(project)
        filename = f"{project.code}_financial_report.pdf"
    elif kind == "voucher":
        expense = get_object_or_404(ChurchMaintenanceExpense, pk=pk, is_voided=False)
        payload = maintenance_voucher_pdf(expense)
        filename = f"{expense.voucher_no}_voucher.pdf"
    elif kind == "sunday" and service_date:
        try: day = date.fromisoformat(service_date)
        except ValueError: from django.http import Http404; raise Http404
        payload = sunday_banking_slip_pdf(day)
        filename = f"CLWC_Sunday_Slip_{day:%Y%m%d}.pdf"
    else:
        from django.http import Http404
        raise Http404
    response = HttpResponse(payload, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
