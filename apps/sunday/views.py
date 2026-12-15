"""Views for Pillar B: Sunday Service Contributions & General Church Maintenance (Strictly Ring-Fenced)."""

from __future__ import annotations

from datetime import datetime

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone

from apps.core.audit import diff_snapshots, record_audit_log, snapshot_instance
from apps.core.models import AuditLog, ChurchProfile, Member, RoleChoices
from apps.core.pagination import (
    has_active_filters,
    is_htmx_fragment,
    paginate,
    redirect_after_form,
    render_form_error,
)
from apps.core.permissions import (
    can_manage_finances,
    can_manage_sunday_services,
    role_required,
)

from .exports import (
    generate_member_tithe_statement_pdf,
    generate_sunday_maintenance_excel,
    generate_sunday_maintenance_report_pdf,
)
from .forms import (
    ChurchMaintenanceExpenseForm,
    SundayFundReconciliationForm,
    SundayServiceOfferingForm,
    TitheRecordForm,
)
from .models import (
    ChurchMaintenanceExpense,
    SundayFundReconciliation,
    SundayServiceOffering,
    TitheRecord,
)
from .services import (
    compute_member_tithe_statement,
    compute_sunday_maintenance_dashboard,
)


def _actor_label(user) -> str:
    return user.get_full_name() or user.get_username()


def _parse_iso_date(raw: str | None):
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), "%Y-%m-%d").date()
    except ValueError:
        return None


@login_required
def sunday_dashboard_view(request) -> HttpResponse:
    """Sunday & General Church Maintenance Dashboard + Real-World Float Reconciliation."""
    recon = SundayFundReconciliation.load()
    allow_fin = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can post float reconciliations.")
        before = snapshot_instance(
            recon,
            ["actual_cash_float_kes", "actual_mpesa_bank_float_kes", "reconciliation_notes"],
        )
        recon_form = SundayFundReconciliationForm(request.POST, instance=recon)
        if recon_form.is_valid():
            updated = recon_form.save(commit=False)
            updated.reconciled_by = _actor_label(request.user)
            updated.reconciled_at = timezone.now()
            updated.save()
            diff = diff_snapshots(
                before,
                snapshot_instance(
                    updated,
                    ["actual_cash_float_kes", "actual_mpesa_bank_float_kes", "reconciliation_notes"],
                ),
            )
            record_audit_log(
                user=request.user,
                action="RECONCILE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=diff,
                request=request,
            )
            messages.success(request, "Updated General Church Cash & M-PESA/Bank float reconciliation.")
            return redirect_after_form(request, "sunday:dashboard")
    else:
        recon_form = SundayFundReconciliationForm(instance=recon)

    snap = compute_sunday_maintenance_dashboard()
    ctx = {
            "active_nav": "sunday_dashboard",
            "fund_context": "SUNDAY",
            "snap": snap,
            "recon_form": recon_form,
        }
    if request.method == "POST" and recon_form.errors:
        return render_form_error(request, "sunday/dashboard.html", ctx, "sunday-reconciliation-form")
    return render(request, "sunday/dashboard.html", ctx)


@login_required
@transaction.atomic
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.PASTOR_COMMITTEE)
def tithes_view(request) -> HttpResponse:
    """Per-Person Tithe Ledger (`TitheRecord`) with inline quick-create congregant/visitor."""
    allow_fin = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can record per-person tithes.")
        form = TitheRecordForm(request.POST, default_recorder=_actor_label(request.user))
        if form.is_valid():
            quick_created = getattr(form, "_created_quick_congregant", None)
            if quick_created is not None:
                record_audit_log(
                    user=request.user,
                    action="QUICK_CREATE_CONGREGANT",
                    instance=quick_created,
                    fund_pillar=AuditLog.FundPillar.SUNDAY,
                    changes={
                        "member_id": quick_created.member_id,
                        "full_name": quick_created.full_name,
                        "is_welfare_member": False,
                    },
                    request=request,
                )
            tithe = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=tithe,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=snapshot_instance(
                    tithe,
                    ["receipt_no", "service_date", "member", "payment_method", "transaction_ref", "amount_kes"],
                ),
                request=request,
            )
            messages.success(
                request,
                f"Recorded tithe receipt {tithe.receipt_no} for {tithe.member.full_name} (KES {tithe.amount_kes:,.2f}).",
            )
            if form.cleaned_data.get("save_and_add_another"):
                batch_key = f"rapid-tithe-{request.user.pk}"
                batch_count = request.session.get(batch_key, 0) + 1
                request.session[batch_key] = batch_count
                return redirect_after_form(request, "sunday:tithes", query_params={
                    "batch": "1", "batch_count": batch_count,
                    "service_date": form.cleaned_data["service_date"].isoformat(),
                    "payment_method": form.cleaned_data["payment_method"],
                })
            request.session.pop(f"rapid-tithe-{request.user.pk}", None)
            return redirect_after_form(request, "sunday:tithes")
    else:
        initial = {}
        if request.GET.get("batch") == "1":
            initial = {key: request.GET[key] for key in ("service_date", "payment_method") if request.GET.get(key)}
        form = TitheRecordForm(initial=initial, default_recorder=_actor_label(request.user))

    q = (request.GET.get("q") or "").strip()
    method_filter = (request.GET.get("method") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    date_from = _parse_iso_date(request.GET.get("date_from"))
    date_to = _parse_iso_date(request.GET.get("date_to"))
    show_voided = request.GET.get("show_voided") == "1"
    qs = TitheRecord.objects.select_related("member", "member__tier")
    if not show_voided:
        qs = qs.filter(is_voided=False)
    if method_filter:
        qs = qs.filter(payment_method=method_filter)
    if len(month_filter) == 7 and month_filter[4] == "-" and month_filter[:4].isdigit() and month_filter[5:].isdigit():
        qs = qs.filter(service_date__year=int(month_filter[:4]), service_date__month=int(month_filter[5:]))
    if date_from:
        qs = qs.filter(service_date__gte=date_from)
    if date_to:
        qs = qs.filter(service_date__lte=date_to)
    if q:
        qs = qs.filter(
            Q(receipt_no__icontains=q)
            | Q(member__full_name__icontains=q)
            | Q(member__member_id__icontains=q)
            | Q(transaction_ref__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("-service_date", "-id"))
    tithes = page_obj.object_list
    snap = compute_sunday_maintenance_dashboard()
    ctx = {
        "active_nav": "sunday_tithes",
        "fund_context": "SUNDAY",
        "form": form,
        "tithes": tithes,
        "snap": snap,
        "q": q,
        "method_filter": method_filter,
        "month_filter": month_filter,
        "date_from": request.GET.get("date_from", ""),
        "date_to": request.GET.get("date_to", ""),
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
        "show_voided": show_voided,
        "church_profile": ChurchProfile.load(),
        "batch_count": request.GET.get("batch_count", ""),
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "sunday/tithes.html", ctx, "tithe-entry-form")
    if is_htmx_fragment(request):
        return render(request, "sunday/partials/tithe_table.html", ctx)
    return render(request, "sunday/tithes.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def tithe_edit_view(request, pk: int) -> HttpResponse:
    tithe = get_object_or_404(TitheRecord, pk=pk)
    fields = ["receipt_no", "service_date", "member", "payment_method", "transaction_ref", "amount_kes", "recorded_by"]
    before = snapshot_instance(tithe, fields)
    form = TitheRecordForm(request.POST or None, instance=tithe)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        diff = diff_snapshots(before, snapshot_instance(updated, fields))
        if diff:
            record_audit_log(
                user=request.user,
                action="UPDATE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=diff,
                request=request,
            )
        messages.success(request, f"Updated tithe receipt {updated.receipt_no}.")
        return redirect("sunday:tithes")
    return render(
        request,
        "sunday/tithe_edit.html",
        {"active_nav": "sunday_tithes", "fund_context": "SUNDAY", "tithe": tithe, "form": form},
    )


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.PASTOR_COMMITTEE)
def tithe_statement_view(request) -> HttpResponse:
    """Member Tithe Statement (Web preview + 1-Page A4 PDF export) filterable by year or date range."""
    all_people = list(Member.objects.select_related("tier").order_by("full_name"))
    selected_id = request.GET.get("member")
    selected_member = None
    if selected_id and str(selected_id).isdigit():
        selected_member = Member.objects.select_related("tier").filter(pk=int(selected_id)).first()
    if selected_member is None and all_people:
        selected_member = all_people[0]

    raw_year = (request.GET.get("year") or "").strip()
    year = int(raw_year) if raw_year.isdigit() else None
    date_from = _parse_iso_date(request.GET.get("date_from"))
    date_to = _parse_iso_date(request.GET.get("date_to"))

    stmt = (
        compute_member_tithe_statement(selected_member, year=year, date_from=date_from, date_to=date_to)
        if selected_member
        else None
    )
    current_yr = timezone.localdate().year
    year_choices = [current_yr - i for i in range(4)]

    ctx = {
            "active_nav": "sunday_tithe_statement",
            "fund_context": "SUNDAY",
            "all_people": all_people,
            "selected_member": selected_member,
            "stmt": stmt,
            "year": year,
            "date_from": date_from.isoformat() if date_from else "",
            "date_to": date_to.isoformat() if date_to else "",
            "year_choices": year_choices,
        }
    response = render(request, "sunday/tithe_statement.html", ctx)
    if is_htmx_fragment(request):
        response["HX-Reselect"] = "#tithe-statement-preview"
        response["HX-Retarget"] = "#tithe-statement-preview"
        response["HX-Reswap"] = "outerHTML"
    return response


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.PASTOR_COMMITTEE)
def tithe_statement_pdf_view(request, member_pk: int) -> HttpResponse:
    member = get_object_or_404(Member, pk=member_pk)
    raw_year = (request.GET.get("year") or "").strip()
    year = int(raw_year) if raw_year.isdigit() else None
    date_from = _parse_iso_date(request.GET.get("date_from"))
    date_to = _parse_iso_date(request.GET.get("date_to"))

    pdf_bytes = generate_member_tithe_statement_pdf(
        member,
        year=year,
        date_from=date_from,
        date_to=date_to,
    )
    filename = f"CLWC_Tithe_Statement_{member.member_id}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def sunday_offerings_view(request) -> HttpResponse:
    """Per-Sunday Bulk Service Offerings (`SundayServiceOffering`)."""
    allow_svc = can_manage_sunday_services(request.user)

    if request.method == "POST":
        if not allow_svc:
            raise PermissionDenied("Your role is not authorized to record Sunday service offerings.")
        form = SundayServiceOfferingForm(request.POST)
        if form.is_valid():
            svc = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=svc,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=snapshot_instance(
                    svc,
                    [
                        "service_code",
                        "service_date",
                        "service_type",
                        "attendance_count",
                        "offertory_kes",
                        "love_offering_kes",
                        "thanksgiving_kes",
                        "total_offering_kes",
                        "cash_amount_kes",
                        "mpesa_bank_amount_kes",
                    ],
                ),
                request=request,
            )
            messages.success(
                request,
                f"Posted {svc.service_code} ({svc.service_type}: KES {svc.total_offering_kes:,.2f}).",
            )
            return redirect_after_form(request, "sunday:offerings")
    else:
        form = SundayServiceOfferingForm()

    q = (request.GET.get("q") or "").strip()
    type_filter = (request.GET.get("service_type") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    show_voided = request.GET.get("show_voided") == "1"
    qs = SundayServiceOffering.objects.all()
    if not show_voided:
        qs = qs.filter(is_voided=False)
    if type_filter:
        qs = qs.filter(service_type=type_filter)
    if len(month_filter) == 7 and month_filter[4] == "-" and month_filter[:4].isdigit() and month_filter[5:].isdigit():
        qs = qs.filter(service_date__year=int(month_filter[:4]), service_date__month=int(month_filter[5:]))
    if q:
        qs = qs.filter(
            Q(service_code__icontains=q)
            | Q(counted_by_primary__icontains=q)
            | Q(counted_by_secondary__icontains=q)
            | Q(mpesa_batch_ref__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("-service_date", "-id"))
    services = page_obj.object_list
    snap = compute_sunday_maintenance_dashboard()
    ctx = {
        "active_nav": "sunday_offerings",
        "fund_context": "SUNDAY",
        "form": form,
        "services": services,
        "snap": snap,
        "q": q,
        "type_filter": type_filter,
        "month_filter": month_filter,
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
        "show_voided": show_voided,
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "sunday/offerings.html", ctx, "offering-entry-form")
    if is_htmx_fragment(request):
        return render(request, "sunday/partials/offering_table.html", ctx)
    return render(
        request,
        "sunday/offerings.html",
        ctx,
    )


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.SECRETARY)
def sunday_offering_edit_view(request, pk: int) -> HttpResponse:
    svc = get_object_or_404(SundayServiceOffering, pk=pk)
    fields = [
        "service_code",
        "service_date",
        "service_type",
        "attendance_count",
        "offertory_kes",
        "love_offering_kes",
        "thanksgiving_kes",
        "total_offering_kes",
        "cash_amount_kes",
        "mpesa_bank_amount_kes",
        "counted_by_primary",
        "counted_by_secondary",
    ]
    before = snapshot_instance(svc, fields)
    form = SundayServiceOfferingForm(request.POST or None, instance=svc)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        diff = diff_snapshots(before, snapshot_instance(updated, fields))
        if diff:
            record_audit_log(
                user=request.user,
                action="UPDATE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=diff,
                request=request,
            )
        messages.success(request, f"Updated Sunday service offering {updated.service_code}.")
        return redirect("sunday:offerings")
    return render(
        request,
        "sunday/offering_edit.html",
        {"active_nav": "sunday_offerings", "fund_context": "SUNDAY", "svc": svc, "form": form},
    )


@login_required
def maintenance_expenses_view(request) -> HttpResponse:
    """General Church Maintenance & Operations Expenditure (`ChurchMaintenanceExpense`)."""
    allow_fin = can_manage_finances(request.user)
    duplicate = None

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can record church maintenance expenses.")
        form = ChurchMaintenanceExpenseForm(request.POST, default_approver=_actor_label(request.user))
        if form.is_valid():
            exp = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=exp,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=snapshot_instance(
                    exp,
                    ["voucher_no", "expense_date", "category", "payee_vendor", "payment_method", "amount_kes", "approved_by"],
                ),
                request=request,
            )
            messages.success(
                request,
                f"Recorded maintenance voucher {exp.voucher_no} ({exp.payee_vendor}: KES {exp.amount_kes:,.2f}).",
            )
            return redirect_after_form(request, "sunday:expenses")
    else:
        initial = {"expense_date": timezone.localdate()}
        duplicate_id = request.GET.get("duplicate", "")
        if duplicate_id.isdigit() and allow_fin:
            duplicate = get_object_or_404(ChurchMaintenanceExpense, pk=int(duplicate_id), is_voided=False)
            initial.update({
                "category": duplicate.category,
                "payee_vendor": duplicate.payee_vendor,
                "description": duplicate.description,
                "payment_method": duplicate.payment_method,
                "amount_kes": duplicate.amount_kes,
                "approved_by": duplicate.approved_by,
                "notes": duplicate.notes,
                "transaction_ref": "",
                "voucher_no": "",
            })
        form = ChurchMaintenanceExpenseForm(initial=initial, default_approver=_actor_label(request.user))

    q = (request.GET.get("q") or "").strip()
    cat_filter = (request.GET.get("category") or "").strip()
    method_filter = (request.GET.get("method") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    show_voided = request.GET.get("show_voided") == "1"
    qs = ChurchMaintenanceExpense.objects.all()
    if not show_voided:
        qs = qs.filter(is_voided=False)
    if cat_filter:
        qs = qs.filter(category=cat_filter)
    if method_filter:
        qs = qs.filter(payment_method=method_filter)
    if len(month_filter) == 7 and month_filter[4] == "-" and month_filter[:4].isdigit() and month_filter[5:].isdigit():
        qs = qs.filter(expense_date__year=int(month_filter[:4]), expense_date__month=int(month_filter[5:]))
    if q:
        qs = qs.filter(
            Q(voucher_no__icontains=q)
            | Q(payee_vendor__icontains=q)
            | Q(description__icontains=q)
            | Q(transaction_ref__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("-expense_date", "-id"))
    expenses = page_obj.object_list
    snap = compute_sunday_maintenance_dashboard()
    ctx = {
        "active_nav": "sunday_expenses",
        "fund_context": "SUNDAY",
        "form": form,
        "expenses": expenses,
        "categories": ChurchMaintenanceExpense.Category.choices,
        "snap": snap,
        "q": q,
        "cat_filter": cat_filter,
        "method_filter": method_filter,
        "month_filter": month_filter,
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
        "show_voided": show_voided,
        "duplicate": duplicate,
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "sunday/expenses.html", ctx, "expense-entry-form")
    if is_htmx_fragment(request):
        return render(request, "sunday/partials/expense_table.html", ctx)
    return render(
        request,
        "sunday/expenses.html",
        ctx,
    )


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def maintenance_expense_edit_view(request, pk: int) -> HttpResponse:
    exp = get_object_or_404(ChurchMaintenanceExpense, pk=pk)
    fields = ["voucher_no", "expense_date", "category", "payee_vendor", "description", "payment_method", "transaction_ref", "amount_kes", "approved_by"]
    before = snapshot_instance(exp, fields)
    form = ChurchMaintenanceExpenseForm(request.POST or None, instance=exp)
    if request.method == "POST" and form.is_valid():
        updated = form.save()
        diff = diff_snapshots(before, snapshot_instance(updated, fields))
        if diff:
            record_audit_log(
                user=request.user,
                action="UPDATE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.SUNDAY,
                changes=diff,
                request=request,
            )
        messages.success(request, f"Updated maintenance voucher {updated.voucher_no}.")
        return redirect("sunday:expenses")
    return render(
        request,
        "sunday/expense_edit.html",
        {"active_nav": "sunday_expenses", "fund_context": "SUNDAY", "exp": exp, "form": form},
    )


@login_required
def export_report_pdf_view(request) -> HttpResponse:
    pdf_bytes = generate_sunday_maintenance_report_pdf()
    filename = f"CLWC_Sunday_Maintenance_Report_{timezone.localdate().isoformat()}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_workbook_xlsx_view(request) -> HttpResponse:
    xlsx_bytes = generate_sunday_maintenance_excel()
    filename = f"CLWC_Sunday_Maintenance_{timezone.localdate().isoformat()}.xlsx"
    response = HttpResponse(
        xlsx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response
