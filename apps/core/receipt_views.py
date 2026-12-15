from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.http import HttpResponse
from django.shortcuts import get_object_or_404

from apps.sunday.models import TitheRecord
from apps.welfare.models import WelfareContribution
from .models import RoleChoices
from .permissions import get_user_role
from .receipt_exports import payment_receipt_pdf


@login_required
def welfare_receipt_view(request, pk):
    record = get_object_or_404(WelfareContribution, pk=pk, is_voided=False)
    return _response(payment_receipt_pdf(record, fund="welfare"), record.receipt_no)


@login_required
def tithe_receipt_view(request, pk):
    if get_user_role(request.user) not in {RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER, RoleChoices.PASTOR_COMMITTEE}:
        raise PermissionDenied("Your role cannot access individual tithe receipts.")
    record = get_object_or_404(TitheRecord, pk=pk, is_voided=False)
    return _response(payment_receipt_pdf(record, fund="sunday"), record.receipt_no)


def _response(payload, receipt_no):
    response = HttpResponse(payload, content_type="application/pdf")
    response["Content-Disposition"] = f'attachment; filename="{receipt_no}_receipt.pdf"'
    return response
