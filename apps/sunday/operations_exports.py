"""Compact one-page A4 operational vouchers and project/service reports."""

from decimal import Decimal
from xml.sax.saxutils import escape

from django.db.models import Sum
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from apps.core.pdf_utils import (
    HEX_BORDER, HEX_EMERALD, HEX_INK, HEX_SURFACE_ALT,
    build_letterhead_table, build_signature_footer, fmt_kes, get_pdf_styles,
    render_single_page_a4,
)
from apps.core.models import ChurchProfile

from .models import ChurchMaintenanceExpense, ChurchProject, ProjectContribution, SundayServiceOffering, TitheRecord

CONTENT_W = 186 * mm


def _table(rows, widths=None):
    table = Table(rows, colWidths=widths or [CONTENT_W * 0.58, CONTENT_W * 0.42], repeatRows=1)
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), HEX_EMERALD),
        ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 8),
        ("TEXTCOLOR", (0, 1), (-1, -1), HEX_INK),
        ("GRID", (0, 0), (-1, -1), .35, HEX_BORDER),
        ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, HEX_SURFACE_ALT]),
        ("ALIGN", (-1, 1), (-1, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    return table


def project_report_pdf(project: ChurchProject) -> bytes:
    styles = get_pdf_styles()
    gifts = project.contributions.filter(is_voided=False).select_related("member").order_by("-payment_date", "-id")
    pledges = project.pledges.select_related("member").order_by("-pledge_date", "-id")
    raised = gifts.aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    pledged = pledges.aggregate(total=Sum("pledged_amount_kes"))["total"] or Decimal("0.00")
    rows = [["Date / receipt", "Contributor", "Amount"]]
    for gift in gifts[:18]:
        rows.append([gift.payment_date.strftime("%d %b %Y") + " / " + gift.receipt_no, escape(gift.member.full_name if gift.member_id else gift.donor_name), fmt_kes(gift.amount_kes)])
    if len(rows) == 1: rows.append(["No gifts recorded", "", fmt_kes(Decimal("0.00"))])
    story = [build_letterhead_table(title="Project Financial Report", subtitle=f"{project.code} - {project.name}", accent_color=HEX_EMERALD, content_width=CONTENT_W), Spacer(1, 5 * mm)]
    story.append(Paragraph(f"Target: {fmt_kes(project.target_amount_kes)} &nbsp; Raised: {fmt_kes(raised)} &nbsp; Pledged: {fmt_kes(pledged)}", styles["cell"]))
    story.append(Spacer(1, 3 * mm)); story.append(_table(rows, [CONTENT_W * .34, CONTENT_W * .39, CONTENT_W * .27]))
    story.extend([Spacer(1, 5 * mm), *build_signature_footer(left_label="Prepared by (Treasurer)", middle_label="Verified by (Senior Pastor)", content_width=CONTENT_W)])
    return render_single_page_a4(story, doc_title=f"{project.code} project report")


def sunday_banking_slip_pdf(service_date) -> bytes:
    styles = get_pdf_styles()
    services = SundayServiceOffering.objects.filter(service_date=service_date, is_voided=False).order_by("service_type")
    tithes = TitheRecord.objects.filter(service_date=service_date, is_voided=False)
    cash_services = services.aggregate(total=Sum("cash_amount_kes"))["total"] or Decimal("0.00")
    digital_services = services.aggregate(total=Sum("mpesa_bank_amount_kes"))["total"] or Decimal("0.00")
    cash_tithes = tithes.filter(payment_method="Cash").aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    digital_tithes = tithes.exclude(payment_method="Cash").aggregate(total=Sum("amount_kes"))["total"] or Decimal("0.00")
    attendance = sum((s.attendance_count or 0) for s in services)
    rows = [["Service", "Attendance", "Cash counted", "M-PESA / bank"]]
    for service in services[:8]:
        rows.append([service.service_type, str(service.attendance_count or 0), fmt_kes(service.cash_amount_kes), fmt_kes(service.mpesa_bank_amount_kes)])
    if len(rows) == 1: rows.append(["No offering record", "0", fmt_kes(Decimal("0")), fmt_kes(Decimal("0"))])
    rows.append(["Sunday total", str(attendance), fmt_kes(cash_services + cash_tithes), fmt_kes(digital_services + digital_tithes)])
    story = [build_letterhead_table(title="Sunday Counting & Banking Slip", subtitle=service_date.strftime("%A, %d %B %Y"), accent_color=HEX_EMERALD, content_width=CONTENT_W), Spacer(1, 5 * mm)]
    story.append(Paragraph(f"Per-person tithes: Cash {fmt_kes(cash_tithes)}; M-PESA / bank {fmt_kes(digital_tithes)}", styles["cell"]))
    story.append(Spacer(1, 3 * mm)); story.append(_table(rows, [CONTENT_W * .34, CONTENT_W * .14, CONTENT_W * .26, CONTENT_W * .26]))
    story.extend([Spacer(1, 8 * mm), *build_signature_footer(left_label="Counter 1", middle_label="Counter 2", content_width=CONTENT_W)])
    story.extend([Spacer(1, 6 * mm), Paragraph(f"Treasurer: {escape(ChurchProfile.load().treasurer_name or '________________________')} &nbsp;&nbsp; Date: _______________", styles["cell"])])
    return render_single_page_a4(story, doc_title="CLWC Sunday banking slip")


def maintenance_voucher_pdf(expense: ChurchMaintenanceExpense) -> bytes:
    styles = get_pdf_styles()
    rows = [["Voucher", escape(expense.voucher_no)], ["Date", expense.expense_date.strftime("%d %B %Y")], ["Category", escape(expense.category)], ["Payee", escape(expense.payee_vendor)], ["Description", escape(expense.description)], ["Payment", escape(expense.payment_method)], ["Reference", escape(expense.transaction_ref or "-" )], ["Amount", fmt_kes(expense.amount_kes)], ["Approved by", escape(expense.approved_by)]]
    story = [build_letterhead_table(title="Payment Voucher", subtitle=f"{expense.voucher_no} - {expense.expense_date:%d %b %Y}", accent_color=HEX_EMERALD, content_width=CONTENT_W), Spacer(1, 5 * mm), _table([["Field", "Details"], *rows])]
    story.extend([Spacer(1, 7 * mm), *build_signature_footer(left_label="Prepared by", middle_label="Approved by", content_width=CONTENT_W)])
    return render_single_page_a4(story, doc_title=f"{expense.voucher_no} payment voucher")
