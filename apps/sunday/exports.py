"""PDF (ReportLab 1-page A4) and Excel (openpyxl) exports for Pillar B: Sunday Service & General Church Maintenance."""

from __future__ import annotations

import io
from datetime import date

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.units import mm
from reportlab.platypus import Paragraph, Spacer, Table, TableStyle

from apps.core.models import Member
from apps.core.pdf_utils import (
    HEX_BORDER,
    HEX_EMERALD,
    HEX_EMERALD_DEEP,
    HEX_INK,
    HEX_NAVY,
    HEX_SURFACE_ALT,
    build_letterhead_table,
    build_signature_footer,
    fmt_kes,
    get_pdf_styles,
    render_single_page_a4,
)

from .models import ChurchMaintenanceExpense, SundayServiceOffering, TitheRecord
from .services import compute_member_tithe_statement, compute_sunday_maintenance_dashboard

CONTENT_W = 186 * mm


def generate_member_tithe_statement_pdf(
    member: Member,
    *,
    year: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> bytes:
    """Official 1-Page A4 Per-Person Tithe Statement."""
    stmt = compute_member_tithe_statement(
        member,
        year=year,
        date_from=date_from,
        date_to=date_to,
    )
    styles = get_pdf_styles()
    today = stmt["generated_on"]

    story: list = [
        build_letterhead_table(
            title="OFFICIAL MEMBER TITHE STEWARDSHIP STATEMENT",
            subtitle=f"Sunday Service & General Church Fund (Ring-Fenced)  |  Period: {stmt['period_label']}  |  Issued: {today.isoformat()}",
            accent_color=HEX_EMERALD_DEEP,
            content_width=CONTENT_W,
        ),
        Spacer(1, 3 * mm),
    ]

    half_w = (CONTENT_W - 4 * mm) / 2
    member_type = (
        f"Welfare & Church Member ({member.tier.name})"
        if (member.is_welfare_member and member.tier_id)
        else "General Church Congregant"
    )
    left_rows = [
        ["CONGREGANT / MEMBER DETAILS", ""],
        ["Directory ID", member.member_id],
        ["Full Name", member.full_name],
        ["Phone Number", member.phone_number or "-"],
        ["Directory Classification", member_type],
        ["Statement Period", stmt["period_label"]],
    ]
    right_rows = [
        ["TITHE SUMMARY BY CHANNEL", ""],
        ["M-PESA Tithes", fmt_kes(stmt["mpesa_total_kes"])],
        ["Cash Tithes", fmt_kes(stmt["cash_total_kes"])],
        ["Bank Transfer Tithes", fmt_kes(stmt["bank_total_kes"])],
        ["Receipts Posted", str(stmt["receipts_count"])],
        ["Total Tithes Contributed", fmt_kes(stmt["total_tithes_kes"])],
    ]

    l_tbl = Table(left_rows, colWidths=[half_w * 0.42, half_w * 0.58])
    l_tbl.setStyle(
        TableStyle(
            [
                ("SPAN", (0, 0), (1, 0)),
                ("BACKGROUND", (0, 0), (1, 0), HEX_EMERALD),
                ("TEXTCOLOR", (0, 0), (1, 0), colors.white),
                ("FONTNAME", (0, 0), (1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.7),
                ("GRID", (0, 0), (-1, -1), 0.4, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )

    r_tbl = Table(right_rows, colWidths=[half_w * 0.52, half_w * 0.48])
    r_tbl.setStyle(
        TableStyle(
            [
                ("SPAN", (0, 0), (1, 0)),
                ("BACKGROUND", (0, 0), (1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (1, 0), colors.white),
                ("FONTNAME", (0, 0), (1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (1, -1), colors.HexColor("#ECFDF5")),
                ("ALIGN", (1, 1), (1, -1), "RIGHT"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.7),
                ("GRID", (0, 0), (-1, -1), 0.4, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )

    top_grid = Table([[l_tbl, "", r_tbl]], colWidths=[half_w, 4 * mm, half_w])
    top_grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(top_grid)
    story.append(Spacer(1, 3 * mm))

    records = stmt["records"]
    shown = records[:18]
    heading = (
        f"ITEMIZED TITHE RECEIPTS (SHOWING LATEST {len(shown)} OF {len(records)} RECEIPTS IN PERIOD)"
        if len(records) > 18
        else f"ITEMIZED TITHE RECEIPTS ({len(records)} RECEIPTS IN PERIOD)"
    )
    story.append(Paragraph(heading, styles["section"]))

    t_rows = [["Receipt No", "Service Date", "Payment Method", "Transaction Ref", "Recorded By", "Amount (KES)"]]
    if shown:
        for rec in shown:
            t_rows.append(
                [
                    rec.receipt_no,
                    rec.service_date.isoformat(),
                    rec.payment_method,
                    rec.transaction_ref or "CASH",
                    (rec.recorded_by or "-")[:24],
                    f"{rec.amount_kes:,.2f}",
                ]
            )
    else:
        t_rows.append(["-", "-", "-", "-", "No tithe receipts recorded in selected period", "0.00"])

    t_rows.append(["TOTAL TITHES IN PERIOD", "", "", "", "", f"{stmt['total_tithes_kes']:,.2f}"])

    t_tbl = Table(
        t_rows,
        colWidths=[32 * mm, 24 * mm, 26 * mm, 32 * mm, 38 * mm, CONTENT_W - 152 * mm],
    )
    t_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_EMERALD_DEEP),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("SPAN", (0, -1), (4, -1)),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#ECFDF5")),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.5),
                ("ALIGN", (5, 1), (5, -1), "RIGHT"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, HEX_SURFACE_ALT]),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(t_tbl)
    story.append(Spacer(1, 4 * mm))

    story.extend(
        build_signature_footer(
            left_label="Prepared by (Church Treasurer)",
            middle_label="Pastoral Blessing (Senior Pastor)",
            note_text=(
                "STEWARDSHIP NOTE: Thank you for your faithful tithe stewardship at Christian Life Worship Centre - IPHCA. "
                "Tithes are strictly ring-fenced within the Sunday Service & General Church Ministry Fund."
            ),
            content_width=CONTENT_W,
        )
    )
    return render_single_page_a4(story, doc_title=f"CLWC Tithe Statement - {member.full_name}")


def generate_sunday_maintenance_report_pdf(*, as_of_date: date | None = None) -> bytes:
    """Official 1-Page A4 Sunday & General Church Maintenance Financial Report."""
    snap = compute_sunday_maintenance_dashboard(as_of_date=as_of_date)
    styles = get_pdf_styles()
    today = snap["as_of_date"]
    recon = snap["reconciliation"]

    story: list = [
        build_letterhead_table(
            title="SUNDAY SERVICE CONTRIBUTIONS & CHURCH MAINTENANCE FINANCIAL REPORT",
            subtitle=f"Sunday & General Church Maintenance Fund (Strictly Ring-Fenced)  |  Report Date: {today.isoformat()}",
            accent_color=HEX_EMERALD_DEEP,
            content_width=CONTENT_W,
        ),
        Spacer(1, 2.5 * mm),
    ]

    kpi_rows = [
        [
            f"Total Tithes\n{fmt_kes(snap['total_tithes_kes'])}",
            f"Sunday Offertory\n{fmt_kes(snap['total_offertory_kes'])}",
            f"Love Offerings\n{fmt_kes(snap['total_love_offering_kes'])}",
            f"Thanksgiving\n{fmt_kes(snap['total_thanksgiving_kes'])}",
        ],
        [
            f"Gross Sunday Income\n{fmt_kes(snap['gross_sunday_income_kes'])}",
            f"Maintenance Spent\n{fmt_kes(snap['total_maintenance_spent_kes'])}",
            f"Net General Balance\n{fmt_kes(snap['net_maintenance_balance_kes'])}",
            f"Services / Vouchers\n{snap['services_count']} svcs / {snap['vouchers_count']} exp",
        ],
    ]
    kpi_tbl = Table(kpi_rows, colWidths=[CONTENT_W / 4.0] * 4)
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), HEX_SURFACE_ALT),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.7),
                ("TEXTCOLOR", (0, 0), (-1, -1), HEX_INK),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 3.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3.5),
            ]
        )
    )
    story.append(kpi_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Side-by-side: Spend by Category (left) + Real-World Float Reconciliation & 6-Month Summary (right)
    half_w = (CONTENT_W - 4 * mm) / 2
    cat_rows = [["Maintenance Category", "Spent (KES)", "Share"]]
    for c in snap["category_breakdown"]:
        cat_rows.append([c["category"][:32], f"{c['amount_kes']:,.2f}", f"{c['share_pct']}%"])
    cat_rows.append(["Total Maintenance Spent", f"{snap['total_maintenance_spent_kes']:,.2f}", "100.0%"])
    cat_tbl = Table(cat_rows, colWidths=[half_w * 0.56, half_w * 0.28, half_w * 0.16])
    cat_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_EMERALD),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#ECFDF5")),
                ("FONTSIZE", (0, 0), (-1, -1), 7.0),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 1.8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.8),
            ]
        )
    )

    fl_rows = [
        ["GENERAL CHURCH FLOAT RECONCILIATION", "AMOUNT"],
        ["Expected Cash Float (Ledger)", fmt_kes(snap["expected_cash_float_kes"])],
        ["Actual Cash-on-Hand", fmt_kes(recon.actual_cash_float_kes)],
        ["Cash Float Variance", fmt_kes(snap["cash_float_variance"])],
        ["Expected M-PESA/Bank Float", fmt_kes(snap["expected_mpesa_bank_float_kes"])],
        ["Actual M-PESA/Bank Statement", fmt_kes(recon.actual_mpesa_bank_float_kes)],
        ["M-PESA/Bank Variance", fmt_kes(snap["mpesa_bank_float_variance"])],
    ]
    fl_tbl = Table(fl_rows, colWidths=[half_w * 0.60, half_w * 0.40])
    fl_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.1),
                ("ALIGN", (1, 1), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
            ]
        )
    )

    m_rows = [["Month", "Gross In", "Maint. Out", "Net"]]
    for m in snap["monthly_summary"]:
        m_rows.append(
            [
                m["month_label"],
                f"{m['gross_income_kes']:,.0f}",
                f"{m['maintenance_spent_kes']:,.0f}",
                f"{m['net_surplus_kes']:,.0f}",
            ]
        )
    m_tbl = Table(m_rows, colWidths=[half_w * 0.25] * 4)
    m_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_EMERALD_DEEP),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.0),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 1.8),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 1.8),
            ]
        )
    )

    mid_grid = Table([[cat_tbl, "", [fl_tbl, Spacer(1, 2 * mm), m_tbl]]], colWidths=[half_w, 4 * mm, half_w])
    mid_grid.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(mid_grid)
    story.append(Spacer(1, 2.5 * mm))

    # Weekly Sunday Service Register (latest 6 services)
    story.append(Paragraph("RECENT SUNDAY SERVICE OFFERING REGISTER (DUAL-USHER VERIFIED)", styles["section"]))
    svc_rows = [["Service Code", "Date", "Service Type", "Offertory", "Love Off.", "Thanksgiving", "Total (KES)", "Counters"]]
    for s in snap["recent_services"][:6]:
        svc_rows.append(
            [
                s.service_code,
                s.service_date.isoformat(),
                s.service_type[:18],
                f"{s.offertory_kes:,.0f}",
                f"{s.love_offering_kes:,.0f}",
                f"{s.thanksgiving_kes:,.0f}",
                f"{s.total_offering_kes:,.2f}",
                f"{s.counted_by_primary.split()[0]} & {s.counted_by_secondary.split()[0]}",
            ]
        )
    if len(svc_rows) == 1:
        svc_rows.append(["-", "-", "No Sunday service offerings posted yet", "0", "0", "0", "0.00", "-"])
    svc_tbl = Table(
        svc_rows,
        colWidths=[30 * mm, 20 * mm, 30 * mm, 20 * mm, 20 * mm, 21 * mm, 23 * mm, CONTENT_W - 164 * mm],
    )
    svc_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.0),
                ("ALIGN", (3, 1), (6, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(svc_tbl)
    story.append(Spacer(1, 3 * mm))

    story.extend(
        build_signature_footer(
            left_label="Prepared by (Church Treasurer)",
            middle_label="Approved by (Senior Pastor / Board)",
            note_text="RING-FENCE CERTIFICATION: All Sunday Service & General Church Maintenance balances are strictly isolated from the Church Welfare Pool.",
            content_width=CONTENT_W,
        )
    )
    return render_single_page_a4(story, doc_title=f"CLWC Sunday & Maintenance Report - {today.isoformat()}")


# ---------------------------------------------------------------------------
# Excel Export (`openpyxl` — Arial font, live formulas, explicit number formats)
# ---------------------------------------------------------------------------
FONT_HEADER = Font(name="Arial", size=10, bold=True, color="FFFFFF")
FONT_TITLE = Font(name="Arial", size=12, bold=True, color="0F6A52")
FONT_INPUT = Font(name="Arial", size=10, color="0000FF")
FONT_FORMULA = Font(name="Arial", size=10, color="000000")
FONT_TOTAL = Font(name="Arial", size=10, bold=True, color="000000")
FILL_HEADER = PatternFill("solid", start_color="0F6A52", end_color="0F6A52")
FILL_TOTAL = PatternFill("solid", start_color="ECFDF5", end_color="ECFDF5")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)
FMT_KES = '"KES "#,##0.00;("KES "#,##0.00);"-"'
FMT_DATE = "yyyy-mm-dd"


def _write_headers(ws, row_idx: int, headers: list[str]) -> None:
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=c_idx, value=h)
        cell.font = FONT_HEADER
        cell.fill = FILL_HEADER
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER


def _autosize_sheet(ws) -> None:
    for col_cells in ws.columns:
        col_let = get_column_letter(col_cells[0].column)
        max_len = 12
        for cell in col_cells:
            val = str(cell.value or "")
            if not val.startswith("="):
                max_len = max(max_len, min(42, len(val) + 4))
        ws.column_dimensions[col_let].width = max_len


def generate_sunday_maintenance_excel(*, as_of_date: date | None = None) -> bytes:
    """Export Pillar B Sunday Service & General Church Maintenance ledgers as an Excel workbook with live formulas."""
    today = as_of_date or timezone.localdate()
    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "01_Maintenance_Summary"
    ws_sum["A1"] = "CLWC IPHCA - SUNDAY SERVICE & GENERAL CHURCH MAINTENANCE REPORT (RING-FENCED)"
    ws_sum["A1"].font = FONT_TITLE
    ws_sum["A2"] = f"Generated on {today.isoformat()} | Strictly separated from Church Welfare Pool"
    ws_sum["A2"].font = Font(name="Arial", size=9, italic=True, color="475569")

    # 02_Tithe_Ledger
    ws_tit = wb.create_sheet("02_Tithe_Ledger")
    _write_headers(
        ws_tit,
        1,
        ["Receipt_No", "Service_Date", "Member_ID", "Full_Name", "Payment_Method", "Transaction_Ref", "Amount_KES", "Recorded_By", "Notes"],
    )
    tithes = list(TitheRecord.objects.filter(is_voided=False).select_related("member").order_by("service_date", "id"))
    for idx, t in enumerate(tithes, start=2):
        ws_tit.cell(idx, 1, t.receipt_no).font = FONT_INPUT
        cd = ws_tit.cell(idx, 2, t.service_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_tit.cell(idx, 3, t.member.member_id).font = FONT_INPUT
        ws_tit.cell(idx, 4, t.member.full_name).font = FONT_INPUT
        ws_tit.cell(idx, 5, t.payment_method).font = FONT_INPUT
        ws_tit.cell(idx, 6, t.transaction_ref).font = FONT_INPUT
        ca = ws_tit.cell(idx, 7, float(t.amount_kes))
        ca.font = FONT_INPUT
        ca.number_format = FMT_KES
        ws_tit.cell(idx, 8, t.recorded_by).font = FONT_INPUT
        ws_tit.cell(idx, 9, t.notes).font = FONT_INPUT
    t_tot = len(tithes) + 2 if tithes else 3
    if not tithes:
        z = ws_tit.cell(2, 7, 0.0)
        z.number_format = FMT_KES
    ws_tit.cell(t_tot, 1, "TOTAL TITHES").font = FONT_TOTAL
    tt = ws_tit.cell(t_tot, 7, f"=SUM(G2:G{t_tot - 1})")
    tt.font = FONT_TOTAL
    tt.fill = FILL_TOTAL
    tt.number_format = FMT_KES

    # 03_Sunday_Service_Offerings
    ws_svc = wb.create_sheet("03_Sunday_Offerings")
    _write_headers(
        ws_svc,
        1,
        [
            "Service_Code",
            "Service_Date",
            "Service_Type",
            "Attendance",
            "Offertory_KES",
            "Love_Offering_KES",
            "Thanksgiving_KES",
            "Total_Offering_KES",
            "Cash_Split_KES",
            "MPESA_Bank_Split_KES",
            "Counted_By_Primary",
            "Counted_By_Secondary",
        ],
    )
    services = list(SundayServiceOffering.objects.filter(is_voided=False).order_by("service_date", "id"))
    for idx, s in enumerate(services, start=2):
        ws_svc.cell(idx, 1, s.service_code).font = FONT_INPUT
        cd = ws_svc.cell(idx, 2, s.service_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_svc.cell(idx, 3, s.service_type).font = FONT_INPUT
        ws_svc.cell(idx, 4, s.attendance_count or 0).font = FONT_INPUT
        for col_i, val in ((5, s.offertory_kes), (6, s.love_offering_kes), (7, s.thanksgiving_kes)):
            c = ws_svc.cell(idx, col_i, float(val))
            c.font = FONT_INPUT
            c.number_format = FMT_KES
        ctot = ws_svc.cell(idx, 8, f"=E{idx}+F{idx}+G{idx}")
        ctot.font = FONT_FORMULA
        ctot.number_format = FMT_KES
        for col_i, val in ((9, s.cash_amount_kes), (10, s.mpesa_bank_amount_kes)):
            c = ws_svc.cell(idx, col_i, float(val))
            c.font = FONT_INPUT
            c.number_format = FMT_KES
        ws_svc.cell(idx, 11, s.counted_by_primary).font = FONT_INPUT
        ws_svc.cell(idx, 12, s.counted_by_secondary).font = FONT_INPUT
    s_tot = len(services) + 2 if services else 3
    if not services:
        for col_i in range(5, 11):
            z = ws_svc.cell(2, col_i, 0.0)
            z.number_format = FMT_KES
    ws_svc.cell(s_tot, 1, "TOTAL SERVICE OFFERINGS").font = FONT_TOTAL
    for col_i, col_let in ((5, "E"), (6, "F"), (7, "G"), (8, "H"), (9, "I"), (10, "J")):
        sc = ws_svc.cell(s_tot, col_i, f"=SUM({col_let}2:{col_let}{s_tot - 1})")
        sc.font = FONT_TOTAL
        sc.fill = FILL_TOTAL
        sc.number_format = FMT_KES

    # 04_Maintenance_Expenses
    ws_exp = wb.create_sheet("04_Maintenance_Expenses")
    _write_headers(
        ws_exp,
        1,
        ["Voucher_No", "Expense_Date", "Category", "Payee_Vendor", "Description", "Payment_Method", "Transaction_Ref", "Amount_KES", "Approved_By"],
    )
    expenses = list(ChurchMaintenanceExpense.objects.filter(is_voided=False).order_by("expense_date", "id"))
    for idx, e in enumerate(expenses, start=2):
        ws_exp.cell(idx, 1, e.voucher_no).font = FONT_INPUT
        cd = ws_exp.cell(idx, 2, e.expense_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_exp.cell(idx, 3, e.category).font = FONT_INPUT
        ws_exp.cell(idx, 4, e.payee_vendor).font = FONT_INPUT
        ws_exp.cell(idx, 5, e.description).font = FONT_INPUT
        ws_exp.cell(idx, 6, e.payment_method).font = FONT_INPUT
        ws_exp.cell(idx, 7, e.transaction_ref).font = FONT_INPUT
        ca = ws_exp.cell(idx, 8, float(e.amount_kes))
        ca.font = FONT_INPUT
        ca.number_format = FMT_KES
        ws_exp.cell(idx, 9, e.approved_by).font = FONT_INPUT
    e_tot = len(expenses) + 2 if expenses else 3
    if not expenses:
        z = ws_exp.cell(2, 8, 0.0)
        z.number_format = FMT_KES
    ws_exp.cell(e_tot, 1, "TOTAL MAINTENANCE SPENT").font = FONT_TOTAL
    te = ws_exp.cell(e_tot, 8, f"=SUM(H2:H{e_tot - 1})")
    te.font = FONT_TOTAL
    te.fill = FILL_TOTAL
    te.number_format = FMT_KES

    # Populate 01_Maintenance_Summary with live cross-sheet formulas
    _write_headers(ws_sum, 4, ["Ring-Fenced Fund Line Item", "Amount (KES)", "Formula / Source"])
    sum_lines = [
        ("Total Per-Person Tithes Collected", f"='02_Tithe_Ledger'!G{t_tot}", "02_Tithe_Ledger total"),
        ("Total Sunday Offertory", f"='03_Sunday_Offerings'!E{s_tot}", "03_Sunday_Offerings Offertory"),
        ("Total Love Offerings", f"='03_Sunday_Offerings'!F{s_tot}", "03_Sunday_Offerings Love Offerings"),
        ("Total Thanksgiving Offerings", f"='03_Sunday_Offerings'!G{s_tot}", "03_Sunday_Offerings Thanksgiving"),
        ("Gross Sunday & Maintenance Income", "=SUM(B5:B8)", "Tithes + Offertory + Love + Thanksgiving"),
        ("Total General Church Maintenance Spent", f"='04_Maintenance_Expenses'!H{e_tot}", "04_Maintenance_Expenses total"),
        ("Net General Church Maintenance Balance", "=B9-B10", "Gross Sunday Income minus Maintenance Spent"),
    ]
    for r_idx, (lbl, form, src) in enumerate(sum_lines, start=5):
        is_key = "Gross" in lbl or "Net " in lbl
        c1 = ws_sum.cell(r_idx, 1, lbl)
        c1.font = FONT_TOTAL if is_key else FONT_FORMULA
        c2 = ws_sum.cell(r_idx, 2, form)
        c2.font = FONT_TOTAL if is_key else FONT_FORMULA
        c2.number_format = FMT_KES
        c3 = ws_sum.cell(r_idx, 3, src)
        c3.font = FONT_FORMULA
        for col_i in (1, 2, 3):
            ws_sum.cell(r_idx, col_i).border = THIN_BORDER
            if is_key:
                ws_sum.cell(r_idx, col_i).fill = FILL_TOTAL

    for ws in wb.worksheets:
        _autosize_sheet(ws)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
