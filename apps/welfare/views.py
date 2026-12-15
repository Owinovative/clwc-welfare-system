"""Views for Pillar A: Church Welfare & MMF Treasury (Strictly Ring-Fenced)."""

from __future__ import annotations

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db.models import Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from apps.core.audit import diff_snapshots, record_audit_log, snapshot_instance
from apps.core.models import AuditLog, ChurchProfile, Member, RoleChoices
from apps.core.pagination import (
    has_active_filters,
    is_htmx_fragment,
    paginate,
    redirect_after_form,
    render_form_error,
)
from apps.core.permissions import can_manage_finances, can_manage_settings, role_required

from .exports import (
    generate_member_welfare_statement_pdf,
    generate_welfare_excel_workbook,
    generate_welfare_executive_pdf,
)
from .forms import (
    LookupOptionCreateForm,
    MMFTransactionForm,
    WelfareContributionForm,
    WelfareDisbursementForm,
    WelfareGovernanceSettingsForm,
    WelfareReconciliationForm,
    WelfareTierForm,
)
from .models import (
    PROTECTED_LOOKUP_VALUES,
    LookupOption,
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareTier,
    ensure_welfare_defaults,
)
from .services import (
    compute_single_member_eligibility,
    compute_welfare_dashboard_snapshot,
    compute_welfare_eligibility_rows,
    get_disbursements_with_cap_check,
    get_mmf_ledger_with_running_balance,
)


def _actor_label(user) -> str:
    return user.get_full_name() or user.get_username()


@login_required
def welfare_dashboard_view(request) -> HttpResponse:
    """Welfare Executive Dashboard, 6-Point Integrity Audit & Real-World Statement Reconciliation (`08_Dashboard`)."""
    cfg = ensure_welfare_defaults()
    allow_recon = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_recon:
            raise PermissionDenied("Only Super Admins and Treasurers can post statement reconciliations.")
        before = snapshot_instance(
            cfg,
            ["actual_cash_on_hand_kes", "actual_mmf_balance_kes", "reconciliation_notes"],
        )
        recon_form = WelfareReconciliationForm(request.POST, instance=cfg)
        if recon_form.is_valid():
            updated = recon_form.save(commit=False)
            updated.reconciled_by = _actor_label(request.user)
            updated.reconciled_at = timezone.now()
            updated.save()
            diff = diff_snapshots(
                before,
                snapshot_instance(
                    updated,
                    ["actual_cash_on_hand_kes", "actual_mmf_balance_kes", "reconciliation_notes"],
                ),
            )
            record_audit_log(
                user=request.user,
                action="RECONCILE",
                instance=updated,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=diff,
                request=request,
            )
            messages.success(request, "Updated real-world Welfare statement reconciliation balances.")
            return redirect_after_form(request, "welfare:dashboard")
    else:
        recon_form = WelfareReconciliationForm(instance=cfg)

    snap = compute_welfare_dashboard_snapshot()
    ctx = {
            "active_nav": "welfare_dashboard",
            "fund_context": "WELFARE",
            "snap": snap,
            "recon_form": recon_form,
        }
    if request.method == "POST" and recon_form.errors:
        return render_form_error(request, "welfare/dashboard.html", ctx, "welfare-reconciliation-form")
    return render(request, "welfare/dashboard.html", ctx)


@login_required
def member_rate_preview_view(request) -> HttpResponse:
    """HTMX fragment auto-displaying selected member's Member ID, Tier, and Expected Monthly Rate."""
    member_pk = request.GET.get("member")
    member = None
    if member_pk and str(member_pk).isdigit():
        member = Member.objects.select_related("tier").filter(pk=int(member_pk), is_welfare_member=True).first()
    return render(request, "welfare/partials/member_rate_preview.html", {"selected_member": member})


@login_required
def contributions_view(request) -> HttpResponse:
    """Welfare Contributions Ledger (`04_Contributions_Ledger`)."""
    cfg = ensure_welfare_defaults()
    allow_fin = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can record welfare contributions.")
        form = WelfareContributionForm(request.POST, default_recorder=_actor_label(request.user))
        if form.is_valid():
            contrib = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=contrib,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=snapshot_instance(
                    contrib,
                    [
                        "receipt_no",
                        "payment_date",
                        "member",
                        "month_covered",
                        "payment_method",
                        "transaction_ref",
                        "base_amount_kes",
                        "topup_amount_kes",
                        "total_paid_kes",
                    ],
                ),
                request=request,
            )
            messages.success(
                request,
                f"Recorded receipt {contrib.receipt_no} for {contrib.member.full_name} (KES {contrib.total_paid_kes:,.2f}).",
            )
            if form.cleaned_data.get("save_and_add_another"):
                batch_key = f"rapid-welfare-{request.user.pk}"
                batch_count = request.session.get(batch_key, 0) + 1
                request.session[batch_key] = batch_count
                return redirect_after_form(request, "welfare:contributions", query_params={
                    "batch": "1", "batch_count": batch_count,
                    "month_covered": form.cleaned_data["month_covered"],
                    "payment_date": form.cleaned_data["payment_date"].isoformat(),
                    "payment_method": form.cleaned_data["payment_method"],
                })
            request.session.pop(f"rapid-welfare-{request.user.pk}", None)
            return redirect_after_form(request, "welfare:contributions")
    else:
        initial = {}
        if request.GET.get("batch") == "1":
            initial = {key: request.GET[key] for key in ("month_covered", "payment_date", "payment_method") if request.GET.get(key)}
        form = WelfareContributionForm(initial=initial, default_recorder=_actor_label(request.user))

    q = (request.GET.get("q") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    method_filter = (request.GET.get("method") or "").strip()
    hygiene_filter = (request.GET.get("hygiene") or "").strip()

    show_voided = request.GET.get("show_voided") == "1"
    qs = WelfareContribution.objects.select_related("member", "member__tier")
    if not show_voided:
        qs = qs.filter(is_voided=False)
    if month_filter:
        qs = qs.filter(month_covered=month_filter)
    if method_filter:
        qs = qs.filter(payment_method=method_filter)
    if hygiene_filter == "missing_ref":
        qs = qs.filter(payment_method="M-PESA", transaction_ref="")
    if q:
        qs = qs.filter(
            Q(receipt_no__icontains=q)
            | Q(member__full_name__icontains=q)
            | Q(member__member_id__icontains=q)
            | Q(transaction_ref__icontains=q)
        )

    page_obj, per_page = paginate(request, qs.order_by("-payment_date", "-id"))
    contributions = page_obj.object_list
    for item in contributions:
        item.computed_status = item.compute_payment_status(cfg)

    snap = compute_welfare_dashboard_snapshot()
    today = timezone.localdate()
    this_month_key = today.strftime("%Y-%m")
    this_month_total = sum(
        (
            c.total_paid_kes
            for c in WelfareContribution.objects.filter(
                is_voided=False,
                payment_date__year=today.year,
                payment_date__month=today.month,
            )
        ),
        start=0,
    )

    ctx = {
        "active_nav": "welfare_contributions",
        "fund_context": "WELFARE",
        "settings": cfg,
        "form": form,
        "contributions": contributions,
        "snap": snap,
        "this_month_key": this_month_key,
        "this_month_total": this_month_total,
        "q": q,
        "month_filter": month_filter,
        "method_filter": method_filter,
        "hygiene_filter": hygiene_filter,
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
        "show_voided": show_voided,
        "batch_count": request.GET.get("batch_count", ""),
    }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "welfare/contributions.html", ctx, "contribution-entry-form")
    if is_htmx_fragment(request):
        return render(request, "welfare/partials/contribution_table.html", ctx)
    return render(request, "welfare/contributions.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def contribution_edit_view(request, pk: int) -> HttpResponse:
    contrib = get_object_or_404(WelfareContribution, pk=pk)
    fields = [
        "receipt_no",
        "payment_date",
        "member",
        "month_covered",
        "payment_method",
        "transaction_ref",
        "base_amount_kes",
        "topup_amount_kes",
        "total_paid_kes",
        "recorded_by",
    ]
    before = snapshot_instance(contrib, fields)
    form = WelfareContributionForm(request.POST or None, instance=contrib)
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
        messages.success(request, f"Updated welfare contribution {updated.receipt_no}.")
        return redirect("welfare:contributions")
    return render(
        request,
        "welfare/contribution_edit.html",
        {"active_nav": "welfare_contributions", "fund_context": "WELFARE", "contrib": contrib, "form": form},
    )


@login_required
def mmf_treasury_view(request) -> HttpResponse:
    """MMF & Treasury Ledger (`05_MMF_Treasury`)."""
    ensure_welfare_defaults()
    allow_fin = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can record MMF movements.")
        form = MMFTransactionForm(request.POST, default_approver=_actor_label(request.user))
        if form.is_valid():
            txn = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=txn,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=snapshot_instance(
                    txn,
                    ["txn_date", "txn_type", "reference", "amount_kes", "signed_mmf_impact", "approved_by"],
                ),
                request=request,
            )
            messages.success(request, f"Posted {txn.txn_type} ({txn.reference}: KES {txn.amount_kes:,.2f}).")
            return redirect_after_form(request, "welfare:mmf")
    else:
        form = MMFTransactionForm(default_approver=_actor_label(request.user))

    show_voided = request.GET.get("show_voided") == "1"
    rows, has_negative, current_balance = get_mmf_ledger_with_running_balance(include_voided=show_voided)
    q = (request.GET.get("q") or "").strip()
    type_filter = (request.GET.get("type") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    if type_filter:
        rows = [row for row in rows if row.txn.txn_type == type_filter]
    if month_filter:
        rows = [row for row in rows if row.txn.txn_date.strftime("%Y-%m") == month_filter]
    if q:
        needle = q.casefold()
        rows = [
            row
            for row in rows
            if needle in row.txn.reference.casefold()
            or needle in row.txn.txn_type.casefold()
            or needle in row.txn.approved_by.casefold()
            or needle in row.txn.notes.casefold()
        ]
    page_obj, per_page = paginate(request, list(reversed(rows)))
    snap = compute_welfare_dashboard_snapshot()
    ctx = {
            "active_nav": "welfare_mmf",
            "fund_context": "WELFARE",
            "form": form,
            "rows": page_obj.object_list,  # running balances are computed on the complete chronological ledger
            "has_negative": has_negative,
            "current_balance": current_balance,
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
        return render_form_error(request, "welfare/mmf_treasury.html", ctx, "mmf-entry-form")
    if is_htmx_fragment(request):
        return render(request, "welfare/partials/mmf_table.html", ctx)
    return render(request, "welfare/mmf_treasury.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def mmf_edit_view(request, pk: int) -> HttpResponse:
    txn = get_object_or_404(MMFTransaction, pk=pk)
    fields = ["txn_date", "txn_type", "reference", "amount_kes", "signed_mmf_impact", "approved_by", "notes"]
    before = snapshot_instance(txn, fields)
    form = MMFTransactionForm(request.POST or None, instance=txn)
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
        messages.success(request, f"Updated MMF transaction {updated.reference}.")
        return redirect("welfare:mmf")
    return render(
        request,
        "welfare/mmf_edit.html",
        {"active_nav": "welfare_mmf", "fund_context": "WELFARE", "txn": txn, "form": form},
    )


@login_required
def disbursements_view(request) -> HttpResponse:
    """Events & Disbursements Ledger with live cumulative `Cap_Check` (`06_Events_Disbursements`)."""
    cfg = ensure_welfare_defaults()
    allow_fin = can_manage_finances(request.user)

    if request.method == "POST":
        if not allow_fin:
            raise PermissionDenied("Only Super Admins and Treasurers can record event disbursements.")
        form = WelfareDisbursementForm(request.POST, default_approver=_actor_label(request.user))
        if form.is_valid():
            disb = form.save()
            record_audit_log(
                user=request.user,
                action="CREATE",
                instance=disb,
                fund_pillar=AuditLog.FundPillar.WELFARE,
                changes=snapshot_instance(
                    disb,
                    [
                        "event_id",
                        "disbursement_date",
                        "event_type",
                        "beneficiary_name",
                        "beneficiary_type",
                        "fund_source",
                        "expense_category",
                        "amount_kes",
                    ],
                ),
                request=request,
            )
            messages.success(
                request,
                f"Recorded disbursement {disb.event_id} ({disb.expense_category}: KES {disb.amount_kes:,.2f}).",
            )
            return redirect_after_form(request, "welfare:disbursements")
    else:
        form = WelfareDisbursementForm(default_approver=_actor_label(request.user))

    q = (request.GET.get("q") or "").strip()
    fund_filter = (request.GET.get("fund") or "").strip()
    show_voided = request.GET.get("show_voided") == "1"
    qs = WelfareDisbursement.objects.select_related("member").order_by("-disbursement_date", "-id")
    if not show_voided:
        qs = qs.filter(is_voided=False)
    if fund_filter:
        qs = qs.filter(fund_source=fund_filter)
    if q:
        qs = qs.filter(
            Q(event_id__icontains=q)
            | Q(beneficiary_name__icontains=q)
            | Q(member__full_name__icontains=q)
            | Q(non_member_name__icontains=q)
            | Q(receipt_ref__icontains=q)
        )

    category_filter = (request.GET.get("category") or "").strip()
    month_filter = (request.GET.get("month") or "").strip()
    if category_filter:
        qs = qs.filter(expense_category=category_filter)
    if len(month_filter) == 7 and month_filter[4] == "-" and month_filter[:4].isdigit() and month_filter[5:].isdigit():
        qs = qs.filter(disbursement_date__year=int(month_filter[:4]), disbursement_date__month=int(month_filter[5:]))
    all_rows, over_cap_count = get_disbursements_with_cap_check(settings_obj=cfg, queryset=qs, include_voided=show_voided)
    page_obj, per_page = paginate(request, all_rows)
    rows = page_obj.object_list
    snap = compute_welfare_dashboard_snapshot()
    ctx = {
            "active_nav": "welfare_disbursements",
            "fund_context": "WELFARE",
            "settings": cfg,
            "form": form,
            "rows": rows,
            "over_cap_count": over_cap_count,
            "snap": snap,
            "q": q,
            "fund_filter": fund_filter,
            "category_filter": category_filter,
            "month_filter": month_filter,
            "categories": WelfareDisbursement.objects.values_list("expense_category", flat=True).distinct().order_by("expense_category"),
            "page_obj": page_obj,
            "per_page": per_page,
            "filters_active": has_active_filters(request),
            "show_voided": show_voided,
        }
    if request.method == "POST" and form.errors:
        return render_form_error(request, "welfare/disbursements.html", ctx, "disbursement-entry-form")
    if is_htmx_fragment(request):
        return render(request, "welfare/partials/disbursement_table.html", ctx)
    return render(request, "welfare/disbursements.html", ctx)


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
def disbursement_edit_view(request, pk: int) -> HttpResponse:
    disb = get_object_or_404(WelfareDisbursement, pk=pk)
    fields = [
        "event_id",
        "disbursement_date",
        "event_type",
        "member",
        "non_member_name",
        "beneficiary_name",
        "beneficiary_type",
        "fund_source",
        "expense_category",
        "amount_kes",
        "receipt_ref",
        "approved_by",
    ]
    before = snapshot_instance(disb, fields)
    form = WelfareDisbursementForm(request.POST or None, instance=disb)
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
        messages.success(request, f"Updated disbursement {updated.event_id}.")
        return redirect("welfare:disbursements")
    return render(
        request,
        "welfare/disbursement_edit.html",
        {"active_nav": "welfare_disbursements", "fund_context": "WELFARE", "disb": disb, "form": form},
    )


@login_required
def eligibility_view(request) -> HttpResponse:
    """Live Eligibility & Arrears Engine (`07_Eligibility_Arrears`)."""
    cfg = ensure_welfare_defaults()
    q = (request.GET.get("q") or "").strip()
    tier_filter = (request.GET.get("tier") or "").strip()
    status_filter = (request.GET.get("standing") or "").strip()
    group_rep_filter = (request.GET.get("group_rep") or "").strip()

    all_rows = compute_welfare_eligibility_rows(settings_obj=cfg)
    filtered_rows = compute_welfare_eligibility_rows(
        settings_obj=cfg,
        search_query=q,
        tier_filter=tier_filter,
        eligibility_filter=status_filter,
    )
    if group_rep_filter:
        filtered_rows = [
            row for row in filtered_rows
            if row.member.tier and row.member.tier.group_rep == group_rep_filter
        ]

    kpis = {
        "eligible": sum(1 for r in all_rows if r.eligibility_status in {"ELIGIBLE", "ELIGIBLE (OVERRIDE)"}),
        "probation": sum(1 for r in all_rows if r.eligibility_status == "PROBATION"),
        "in_arrears": sum(1 for r in all_rows if r.eligibility_status == "IN ARREARS"),
        "total_arrears_kes": sum((r.arrears_kes for r in all_rows), start=0),
    }

    page_obj, per_page = paginate(request, filtered_rows)
    ctx = {
        "active_nav": "welfare_eligibility",
        "fund_context": "WELFARE",
        "settings": cfg,
        "rows": page_obj.object_list,
        "tiers": WelfareTier.objects.all(),
        "kpis": kpis,
        "q": q,
        "tier_filter": tier_filter,
        "status_filter": status_filter,
        "group_rep_filter": group_rep_filter,
        "group_reps": WelfareTier.objects.exclude(group_rep="").values_list("group_rep", flat=True).distinct().order_by("group_rep"),
        "church_profile": ChurchProfile.load(),
        "page_obj": page_obj,
        "per_page": per_page,
        "filters_active": has_active_filters(request),
    }
    if is_htmx_fragment(request):
        return render(request, "welfare/partials/eligibility_table.html", ctx)
    return render(request, "welfare/eligibility.html", ctx)


@login_required
def member_statement_view(request) -> HttpResponse:
    """Official 1-Page Member Welfare Statement preview & selector (`09_Member_Statement`)."""
    cfg = ensure_welfare_defaults()
    welfare_members = list(
        Member.objects.filter(is_welfare_member=True).select_related("tier").order_by("full_name")
    )
    selected_id = request.GET.get("member")
    selected_member = None
    if selected_id and str(selected_id).isdigit():
        selected_member = Member.objects.select_related("tier").filter(
            pk=int(selected_id), is_welfare_member=True
        ).first()
    if selected_member is None and welfare_members:
        selected_member = welfare_members[0]

    standing = None
    dependants = []
    contributions = []
    if selected_member:
        standing = compute_single_member_eligibility(selected_member, settings_obj=cfg)
        dependants = list(selected_member.dependants.all().order_by("dependant_id"))
        contributions = list(selected_member.welfare_contributions.filter(is_voided=False).order_by("-payment_date", "-id"))
        for c in contributions:
            c.computed_status = c.compute_payment_status(cfg)

    ctx = {
            "active_nav": "welfare_statement",
            "fund_context": "WELFARE",
            "settings": cfg,
            "welfare_members": welfare_members,
            "selected_member": selected_member,
            "standing": standing,
            "dependants": dependants,
            "contributions": contributions,
            "today": timezone.localdate(),
        }
    response = render(request, "welfare/member_statement.html", ctx)
    if is_htmx_fragment(request):
        response["HX-Reselect"] = "#member-statement-preview"
        response["HX-Retarget"] = "#member-statement-preview"
        response["HX-Reswap"] = "outerHTML"
    return response


@login_required
def member_statement_pdf_view(request, member_pk: int) -> HttpResponse:
    member = get_object_or_404(Member, pk=member_pk, is_welfare_member=True)
    pdf_bytes = generate_member_welfare_statement_pdf(member)
    filename = f"CLWC_Welfare_Statement_{member.member_id}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_dashboard_pdf_view(request) -> HttpResponse:
    pdf_bytes = generate_welfare_executive_pdf()
    filename = f"CLWC_Welfare_Executive_Report_{timezone.localdate().isoformat()}.pdf"
    response = HttpResponse(pdf_bytes, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def export_workbook_xlsx_view(request) -> HttpResponse:
    xlsx_bytes = generate_welfare_excel_workbook()
    filename = f"CLWC_Welfare_Treasury_{timezone.localdate().isoformat()}.xlsx"
    response = HttpResponse(
        xlsx_bytes,
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
    )
    response["Content-Disposition"] = f'attachment; filename="{filename}"'
    return response


@login_required
def settings_view(request) -> HttpResponse:
    """Welfare Rules, Tiers & Managed Lookups (`01_Settings`)."""
    cfg = ensure_welfare_defaults()
    allow_edit = can_manage_settings(request.user)
    tiers = list(WelfareTier.objects.all().order_by("sort_order", "name"))

    gov_form = WelfareGovernanceSettingsForm(instance=cfg)
    lookup_form = LookupOptionCreateForm()

    if request.method == "POST":
        if not allow_edit:
            raise PermissionDenied("Only Super Admins and Treasurers can modify Welfare governance rules.")
        form_type = request.POST.get("form_type")

        if form_type == "governance":
            gov_fields = [
                "probation_months",
                "max_arrears_months",
                "min_voluntary_topup_allowed",
                "welfare_start_date",
                "default_bereavement_cap_kes",
                "default_wedding_cap_kes",
            ]
            before = snapshot_instance(cfg, gov_fields)
            gov_form = WelfareGovernanceSettingsForm(request.POST, instance=cfg)
            if gov_form.is_valid():
                updated = gov_form.save()
                diff = diff_snapshots(before, snapshot_instance(updated, gov_fields))
                if diff:
                    record_audit_log(
                        user=request.user,
                        action="UPDATE",
                        instance=updated,
                        fund_pillar=AuditLog.FundPillar.WELFARE,
                        changes=diff,
                        request=request,
                    )
                messages.success(request, "Saved Welfare governance rules.")
                return redirect("welfare:settings")

        elif form_type == "tier":
            tier_obj = get_object_or_404(WelfareTier, pk=request.POST.get("tier_id"))
            before = snapshot_instance(tier_obj, ["monthly_rate_kes", "group_rep", "notes"])
            t_form = WelfareTierForm(request.POST, instance=tier_obj, prefix=f"tier-{tier_obj.pk}")
            if t_form.is_valid():
                updated = t_form.save()
                diff = diff_snapshots(before, snapshot_instance(updated, ["monthly_rate_kes", "group_rep", "notes"]))
                if diff:
                    record_audit_log(
                        user=request.user,
                        action="UPDATE",
                        instance=updated,
                        fund_pillar=AuditLog.FundPillar.WELFARE,
                        changes=diff,
                        request=request,
                    )
                messages.success(request, f"Updated {updated.name} tier settings.")
                return redirect("welfare:settings")

        elif form_type == "lookup_add":
            lookup_form = LookupOptionCreateForm(request.POST)
            if lookup_form.is_valid():
                opt = lookup_form.save()
                record_audit_log(
                    user=request.user,
                    action="CREATE",
                    instance=opt,
                    fund_pillar=AuditLog.FundPillar.WELFARE,
                    changes={"category": opt.category, "value": opt.value},
                    request=request,
                )
                messages.success(request, f"Added lookup option '{opt.value}' under {opt.get_category_display()}.")
                return redirect("welfare:settings")

    tier_forms = [(t, WelfareTierForm(instance=t, prefix=f"tier-{t.pk}")) for t in tiers]
    lookups_by_cat = []
    for cat_val, cat_label in LookupOption.Category.choices:
        opts = list(LookupOption.objects.filter(category=cat_val).order_by("sort_order", "value"))
        lookups_by_cat.append((cat_label, opts))

    return render(
        request,
        "welfare/settings.html",
        {
            "active_nav": "welfare_settings",
            "fund_context": "WELFARE",
            "settings": cfg,
            "gov_form": gov_form,
            "tier_forms": tier_forms,
            "lookup_form": lookup_form,
            "lookups_by_cat": lookups_by_cat,
            "protected_values": PROTECTED_LOOKUP_VALUES,
        },
    )


@login_required
@role_required(RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER)
@require_POST
def toggle_lookup_option_view(request, pk: int) -> HttpResponse:
    opt = get_object_or_404(LookupOption, pk=pk)
    if opt.value in PROTECTED_LOOKUP_VALUES and opt.is_active:
        messages.error(request, f"'{opt.value}' is a core accounting lookup key and cannot be deactivated.")
        return redirect("welfare:settings")
    opt.is_active = not opt.is_active
    opt.save()
    record_audit_log(
        user=request.user,
        action="UPDATE",
        instance=opt,
        fund_pillar=AuditLog.FundPillar.WELFARE,
        changes={"is_active": opt.is_active},
        request=request,
    )
    messages.success(request, f"Updated status for '{opt.value}'.")
    return redirect("welfare:settings")
