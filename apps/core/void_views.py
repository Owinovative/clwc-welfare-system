"""Audited soft reversal workflow for financial entries."""

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.utils import timezone
from django.views.decorators.http import require_http_methods

from apps.sunday.models import ChurchMaintenanceExpense, ProjectContribution, SundayServiceOffering, TitheRecord
from apps.welfare.models import MMFTransaction, WelfareContribution, WelfareDisbursement

from .audit import record_audit_log
from .models import AuditLog, RoleChoices
from .permissions import can_manage_finances

VOIDABLE_MODELS = {
    "welfare-contribution": (WelfareContribution, AuditLog.FundPillar.WELFARE),
    "mmf-transaction": (MMFTransaction, AuditLog.FundPillar.WELFARE),
    "welfare-disbursement": (WelfareDisbursement, AuditLog.FundPillar.WELFARE),
    "tithe": (TitheRecord, AuditLog.FundPillar.SUNDAY),
    "sunday-service": (SundayServiceOffering, AuditLog.FundPillar.SUNDAY),
    "maintenance-expense": (ChurchMaintenanceExpense, AuditLog.FundPillar.SUNDAY),
    "project-contribution": (ProjectContribution, AuditLog.FundPillar.SUNDAY),
}


def _safe_next(request, value: str | None) -> str:
    if value and url_has_allowed_host_and_scheme(
        value,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return value
    return "/"


@login_required
@require_http_methods(["GET", "POST"])
def void_financial_record_view(request, kind: str, pk: int):
    if not can_manage_finances(request.user):
        raise PermissionDenied("Only Super Admins and Treasurers can void financial entries.")
    model, pillar = VOIDABLE_MODELS.get(kind, (None, None))
    if model is None:
        from django.http import Http404
        raise Http404
    record = get_object_or_404(model, pk=pk)
    if request.method == "POST":
        reason = (request.POST.get("void_reason") or "").strip()
        if not reason:
            return render(request, "core/void_record.html", {
                "record": record, "kind": kind, "next_url": _safe_next(request, request.POST.get("next")),
                "void_reason": request.POST.get("void_reason", ""),
                "error": "Enter a reason to void this record.",
            }, status=400)
        if record.is_voided:
            messages.info(request, "This entry is already voided.")
        else:
            with transaction.atomic():
                record.is_voided = True
                record.voided_at = timezone.now()
                record.voided_by = request.user
                record.void_reason = reason[:255]
                record.save(update_fields=["is_voided", "voided_at", "voided_by", "void_reason", "updated_at"])
                record_audit_log(
                    user=request.user, action="VOID", instance=record, fund_pillar=pillar,
                    changes={"void_reason": reason, "voided_at": record.voided_at.isoformat()}, request=request,
                )
            messages.success(request, f"Voided {record}.")
        return redirect(_safe_next(request, request.POST.get("next")))
    return render(request, "core/void_record.html", {
        "record": record,
        "kind": kind,
        "next_url": _safe_next(request, request.GET.get("next")),
        "void_reason": "",
    })
