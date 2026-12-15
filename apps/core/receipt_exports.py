"""Official compact payment receipts for the two operating funds."""

from decimal import Decimal
from xml.sax.saxutils import escape

from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from .models import ChurchProfile
from .pdf_utils import HEX_BORDER, HEX_EMERALD, HEX_CRIMSON, build_letterhead_table, build_signature_footer, fmt_kes, get_pdf_styles, render_single_page_a4


def payment_receipt_pdf(record, *, fund: str) -> bytes:
    profile = ChurchProfile.load()
    styles = get_pdf_styles()
    welfare = fund == "welfare"
    color = HEX_CRIMSON if welfare else HEX_EMERALD
    date = record.payment_date if welfare else record.service_date
    amount = record.total_paid_kes if welfare else record.amount_kes
    payment_ref = record.transaction_ref or "Cash"
    account = profile.welfare_paybill_or_till if welfare else profile.church_paybill_or_till
    account_name = profile.welfare_account_name if welfare else profile.church_account_name
    title = "Welfare Contribution Receipt" if welfare else "Tithe Receipt"
    subtitle = f"{record.receipt_no} - {date:%d %B %Y}"
    lines = [
        ["Received from", escape(record.member.full_name)],
        ["Member ID", escape(record.member.member_id)],
        ["Fund", "Welfare Pool" if welfare else "Church Tithes"],
        ["Amount received", fmt_kes(amount)],
        ["Payment method", escape(record.payment_method)],
        ["Transaction reference", escape(payment_ref)],
        ["Payment account", escape(" / ".join(v for v in [account, account_name] if v) or "Church payment channel")],
        ["Recorded by", escape(record.recorded_by)],
    ]
    table = Table([["Receipt detail", "Record"], *lines], colWidths=[55 * mm, 125 * mm])
    table.setStyle(TableStyle([
        ("BACKGROUND", (0, 0), (-1, 0), color), ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
        ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"), ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 9), ("TEXTCOLOR", (0, 1), (-1, -1), colors.HexColor("#0F172A")),
        ("GRID", (0, 0), (-1, -1), .5, HEX_BORDER), ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("TOPPADDING", (0, 0), (-1, -1), 7), ("BOTTOMPADDING", (0, 0), (-1, -1), 7),
    ]))
    story = [build_letterhead_table(title=title, subtitle=subtitle, accent_color=color, content_width=186 * mm), Spacer(1, 9 * mm), table, Spacer(1, 6 * mm)]
    story.append(Paragraph("Thank you for your faithful giving.", styles["cell"]))
    story.extend([Spacer(1, 8 * mm), *build_signature_footer(left_label="Received by", middle_label="Church signatory", content_width=186 * mm)])
    return render_single_page_a4(story, doc_title=title)
