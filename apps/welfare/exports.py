"""PDF (ReportLab 1-page A4) and Excel (openpyxl) exports for Pillar A: Church Welfare & MMF Treasury."""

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

from apps.core.models import Dependant, Member
from apps.core.pdf_utils import (
    HEX_BORDER,
    HEX_CRIMSON,
    HEX_CRIMSON_DEEP,
    HEX_INK,
    HEX_NAVY,
    HEX_SURFACE_ALT,
    build_letterhead_table,
    build_signature_footer,
    fmt_kes,
    get_pdf_styles,
    render_single_page_a4,
    status_badge_colors,
)

from .models import (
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

CONTENT_W = 186 * mm


def generate_member_welfare_statement_pdf(
    member: Member,
    *,
    as_of_date: date | None = None,
) -> bytes:
    """Official 1-Page A4 Member Welfare Statement (`09_Member_Statement`)."""
    today = as_of_date or timezone.localdate()
    cfg = ensure_welfare_defaults()
    standing = compute_single_member_eligibility(member, as_of_date=today, settings_obj=cfg)
    styles = get_pdf_styles()

    story: list = [
        build_letterhead_table(
            title="OFFICIAL MEMBER WELFARE CONTRIBUTION & ELIGIBILITY STATEMENT",
            subtitle=f"Church Welfare Pool (Ring-Fenced Trust)  |  Statement Date: {today.isoformat()}",
            accent_color=HEX_CRIMSON_DEEP,
            content_width=CONTENT_W,
        ),
        Spacer(1, 3 * mm),
    ]

    # Top two-column grid: Member Profile (left) + Financial & Arrears Summary (right)
    badge_bg, badge_fg = status_badge_colors(standing.eligibility_status)

    profile_data = [
        ["MEMBER PROFILE & ELIGIBILITY", ""],
        ["Member ID", standing.member_id],
        ["Full Name", standing.full_name],
        ["Phone Number", member.phone_number or "-"],
        ["Welfare Group / Tier", f"{standing.tier_name} ({fmt_kes(standing.monthly_rate_kes)}/mo)"],
        ["Join Date", standing.join_date.isoformat()],
        ["Membership Status", f"{standing.status} ({standing.months_since_join} mo since start)"],
        ["Eligibility Standing", standing.eligibility_status],
    ]
    if standing.pastoral_override == Member.PastoralOverride.FORCE_ELIGIBLE:
        profile_data.append(["Pastoral Override", standing.override_reason or "Force Eligible"])

    summary_data = [
        ["FINANCIAL & ARREARS SUMMARY", ""],
        ["Expected Base Dues", fmt_kes(standing.expected_base_kes)],
        ["Total Base Contributed", fmt_kes(standing.total_base_paid_kes)],
        ["Voluntary Top-Ups", fmt_kes(standing.total_topup_kes)],
        ["Total Contributed (All)", fmt_kes(standing.total_contributed_kes)],
        ["Arrears Balance", fmt_kes(standing.arrears_kes)],
        ["Credit / Overpayment", fmt_kes(standing.credit_kes)],
        ["Months In Arrears", f"{standing.months_in_arrears} months ({standing.payments_count} receipts)"],
    ]

    half_w = (CONTENT_W - 4 * mm) / 2
    p_tbl = Table(profile_data, colWidths=[half_w * 0.42, half_w * 0.58])
    p_style = [
        ("SPAN", (0, 0), (1, 0)),
        ("BACKGROUND", (0, 0), (1, 0), HEX_CRIMSON),
        ("TEXTCOLOR", (0, 0), (1, 0), colors.white),
        ("FONTNAME", (0, 0), (1, 0), "Helvetica-Bold"),
        ("FONTSIZE", (0, 0), (-1, -1), 7.6),
        ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
        ("FONTNAME", (1, 1), (1, -1), "Helvetica"),
        ("FONTNAME", (1, 7), (1, 7), "Helvetica-Bold"),
        ("BACKGROUND", (1, 7), (1, 7), badge_bg),
        ("TEXTCOLOR", (1, 7), (1, 7), badge_fg),
        ("GRID", (0, 0), (-1, -1), 0.4, HEX_BORDER),
        ("TOPPADDING", (0, 0), (-1, -1), 3),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
    ]
    p_tbl.setStyle(TableStyle(p_style))

    s_tbl = Table(summary_data, colWidths=[half_w * 0.50, half_w * 0.50])
    s_tbl.setStyle(
        TableStyle(
            [
                ("SPAN", (0, 0), (1, 0)),
                ("BACKGROUND", (0, 0), (1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (1, 0), colors.white),
                ("FONTNAME", (0, 0), (1, 0), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.6),
                ("FONTNAME", (0, 1), (0, -1), "Helvetica-Bold"),
                ("FONTNAME", (1, 1), (1, -1), "Helvetica"),
                ("FONTNAME", (1, 4), (1, 5), "Helvetica-Bold"),
                ("ALIGN", (1, 1), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.4, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 3),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 3),
                ("LEFTPADDING", (0, 0), (-1, -1), 5),
                ("RIGHTPADDING", (0, 0), (-1, -1), 5),
            ]
        )
    )

    outer_cards = Table([[p_tbl, "", s_tbl]], colWidths=[half_w, 4 * mm, half_w])
    outer_cards.setStyle(
        TableStyle(
            [
                ("VALIGN", (0, 0), (-1, -1), "TOP"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
                ("TOPPADDING", (0, 0), (-1, -1), 0),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    story.append(outer_cards)
    story.append(Spacer(1, 2.5 * mm))

    # Covered Dependants Section
    story.append(Paragraph("COVERED DEPENDANTS REGISTRY", styles["section"]))
    deps = list(member.dependants.all().order_by("dependant_id"))
    dep_rows = [["Dependant ID", "Dependant Full Name", "Relationship", "Date Added", "Notes"]]
    if deps:
        for d in deps[:8]:
            dep_rows.append(
                [
                    d.dependant_id,
                    d.dependant_name,
                    d.relationship,
                    d.date_added.isoformat(),
                    (d.notes or "-")[:46],
                ]
            )
    else:
        dep_rows.append(["-", "No covered dependants registered on file", "-", "-", "-"])

    dep_tbl = Table(
        dep_rows,
        colWidths=[24 * mm, 54 * mm, 30 * mm, 24 * mm, CONTENT_W - 132 * mm],
    )
    dep_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -1), "Helvetica"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.4),
                ("ROWBACKGROUNDS", (0, 1), (-1, -1), [colors.white, HEX_SURFACE_ALT]),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(dep_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Itemized Contribution History (up to 12 latest receipts so 1-page A4 stays crisp)
    all_contribs = list(member.welfare_contributions.filter(is_voided=False).order_by("-payment_date", "-id"))
    shown_contribs = all_contribs[:12]
    hist_heading = (
        f"ITEMIZED CONTRIBUTION HISTORY (SHOWING LATEST {len(shown_contribs)} OF {len(all_contribs)} RECEIPTS)"
        if len(all_contribs) > 12
        else f"ITEMIZED CONTRIBUTION HISTORY ({len(all_contribs)} RECEIPTS)"
    )
    story.append(Paragraph(hist_heading, styles["section"]))

    hist_rows = [
        [
            "Receipt No",
            "Date",
            "Month",
            "Method",
            "Reference",
            "Base (KES)",
            "Top-Up (KES)",
            "Total (KES)",
        ]
    ]
    if shown_contribs:
        for c in shown_contribs:
            hist_rows.append(
                [
                    c.receipt_no,
                    c.payment_date.isoformat(),
                    c.month_covered,
                    c.payment_method,
                    c.transaction_ref or "MISSING REF",
                    f"{c.base_amount_kes:,.2f}",
                    f"{c.topup_amount_kes:,.2f}",
                    f"{c.total_paid_kes:,.2f}",
                ]
            )
    else:
        hist_rows.append(["-", "-", "-", "-", "No welfare contributions posted yet", "0.00", "0.00", "0.00"])

    hist_rows.append(
        [
            "TOTAL CONTRIBUTED (ALL-TIME)",
            "",
            "",
            "",
            "",
            f"{standing.total_base_paid_kes:,.2f}",
            f"{standing.total_topup_kes:,.2f}",
            f"{standing.total_contributed_kes:,.2f}",
        ]
    )

    hist_tbl = Table(
        hist_rows,
        colWidths=[22 * mm, 21 * mm, 18 * mm, 23 * mm, 30 * mm, 23 * mm, 23 * mm, CONTENT_W - 160 * mm],
    )
    hist_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_CRIMSON_DEEP),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, 1), (-1, -2), "Helvetica"),
                ("SPAN", (0, -1), (4, -1)),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FEF2F2")),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.3),
                ("ALIGN", (5, 1), (7, -1), "RIGHT"),
                ("ROWBACKGROUNDS", (0, 1), (-1, -2), [colors.white, HEX_SURFACE_ALT]),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
                ("LEFTPADDING", (0, 0), (-1, -1), 4),
                ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(hist_tbl)
    story.append(Spacer(1, 3.5 * mm))

    story.extend(
        build_signature_footer(
            left_label="Prepared by (Welfare Treasurer)",
            middle_label="Verified by (Welfare Chair / Sec)",
            note_text=(
                "OFFICIAL TREASURY NOTE: This statement reflects posted contributions in the ring-fenced CLWC IPHCA "
                "Church Welfare Ledger. Report any M-PESA SMS reference inquiry to the Welfare Treasurer."
            ),
            content_width=CONTENT_W,
        )
    )

    return render_single_page_a4(
        story,
        doc_title=f"CLWC Welfare Statement - {member.full_name} ({member.member_id})",
    )


def generate_welfare_executive_pdf(*, as_of_date: date | None = None) -> bytes:
    """Official 1-Page A4 Welfare Executive Committee Financial Report (`08_Dashboard`)."""
    snap = compute_welfare_dashboard_snapshot(as_of_date=as_of_date)
    styles = get_pdf_styles()
    today = snap["as_of_date"]

    story: list = [
        build_letterhead_table(
            title="WELFARE EXECUTIVE FINANCIAL REPORT & 6-POINT INTEGRITY AUDIT",
            subtitle=(
                f"Church Welfare Pool & MMF Treasury (Strictly Ring-Fenced)  |  "
                f"Report Date: {today.isoformat()}  |  System Health: {snap['health_score']}/6"
            ),
            accent_color=HEX_CRIMSON_DEEP,
            content_width=CONTENT_W,
        ),
        Spacer(1, 2.5 * mm),
    ]

    # 8 KPI Grid (2 rows x 4 columns)
    kpi_rows = [
        [
            f"Active Members\n{snap['active_members_count']}",
            f"Base Dues Collected\n{fmt_kes(snap['base_dues_collected'])}",
            f"Voluntary Top-Ups\n{fmt_kes(snap['voluntary_topups'])}",
            f"Net Welfare Pool\n{fmt_kes(snap['net_welfare_pool_balance'])}",
        ],
        [
            f"Current MMF Balance\n{fmt_kes(snap['current_mmf_balance'])}",
            f"Operating Cash Float\n{fmt_kes(snap['operating_cash_float'])}",
            f"Welfare Pool Disbursed\n{fmt_kes(snap['welfare_pool_disbursed'])}",
            f"Church + Special Disb.\n{fmt_kes(snap['main_church_plus_special'])}",
        ],
    ]
    kpi_tbl = Table(kpi_rows, colWidths=[CONTENT_W / 4.0] * 4)
    kpi_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, -1), HEX_SURFACE_ALT),
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.8),
                ("TEXTCOLOR", (0, 0), (-1, -1), HEX_INK),
                ("ALIGN", (0, 0), (-1, -1), "CENTER"),
                ("GRID", (0, 0), (-1, -1), 0.5, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 4),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
            ]
        )
    )
    story.append(kpi_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Side-by-side: Group Collection Breakdown (left) + Reconciliation & 6-Point Health (right)
    half_w = (CONTENT_W - 4 * mm) / 2
    g_rows = [["Group", "Active", "Expected", "Paid", "Rate"]]
    for g in snap["group_breakdown"]:
        g_rows.append(
            [
                g["group"],
                str(g["active_count"]),
                f"{g['expected_base_kes']:,.0f}",
                f"{g['actual_paid_kes']:,.0f}",
                f"{g['collection_rate_pct']}%",
            ]
        )
    gt = snap["group_totals"]
    g_rows.append(
        [
            "Total",
            str(gt["active_count"]),
            f"{gt['expected_base_kes']:,.0f}",
            f"{gt['actual_paid_kes']:,.0f}",
            f"{gt['collection_rate_pct']}%",
        ]
    )
    g_tbl = Table(g_rows, colWidths=[half_w * 0.24, half_w * 0.14, half_w * 0.22, half_w * 0.22, half_w * 0.18])
    g_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_CRIMSON),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FEF2F2")),
                ("FONTSIZE", (0, 0), (-1, -1), 7.3),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.5),
            ]
        )
    )

    cfg = snap["settings"]
    r_rows = [
        ["RECONCILIATION & INTEGRITY AUDIT", "VALUE"],
        ["Ledger Double-Check Variance", fmt_kes(snap["ledger_variance"])],
        ["Actual M-PESA / Cash Statement", fmt_kes(cfg.actual_cash_on_hand_kes)],
        ["Real-World Cash Variance", fmt_kes(snap["cash_variance"])],
        ["Actual MMF Statement Balance", fmt_kes(cfg.actual_mmf_balance_kes)],
        ["MMF Statement Variance", fmt_kes(snap["mmf_variance"])],
        ["6-Point System Health Score", f"{snap['health_score']} / 6"],
    ]
    r_tbl = Table(r_rows, colWidths=[half_w * 0.62, half_w * 0.38])
    r_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.3),
                ("ALIGN", (1, 1), (1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2.2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2.2),
            ]
        )
    )

    mid_tbl = Table([[g_tbl, "", r_tbl]], colWidths=[half_w, 4 * mm, half_w])
    mid_tbl.setStyle(TableStyle([("VALIGN", (0, 0), (-1, -1), "TOP"), ("LEFTPADDING", (0, 0), (-1, -1), 0), ("RIGHTPADDING", (0, 0), (-1, -1), 0)]))
    story.append(mid_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Event Disbursements Matrix
    story.append(Paragraph("ITEMIZED EVENT DISBURSEMENTS (CATEGORY X FUND SOURCE)", styles["section"]))
    ev_rows = [["Expense Category", "Welfare Pool", "Main Church", "Special Coll.", "Total (KES)"]]
    for row in snap["event_matrix"]:
        ev_rows.append(
            [
                row["category"],
                f"{row['welfare_pool_kes']:,.2f}",
                f"{row['main_church_kes']:,.2f}",
                f"{row['special_collection_kes']:,.2f}",
                f"{row['total_kes']:,.2f}",
            ]
        )
    ev_rows.append(
        [
            "Total Disbursed",
            f"{snap['welfare_pool_disbursed']:,.2f}",
            f"{snap['main_church_disbursed']:,.2f}",
            f"{snap['special_collection_disbursed']:,.2f}",
            f"{snap['total_all_disbursed']:,.2f}",
        ]
    )
    ev_tbl = Table(ev_rows, colWidths=[58 * mm, 32 * mm, 32 * mm, 32 * mm, CONTENT_W - 154 * mm])
    ev_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_NAVY),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), HEX_SURFACE_ALT),
                ("FONTSIZE", (0, 0), (-1, -1), 7.2),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(ev_tbl)
    story.append(Spacer(1, 2.5 * mm))

    # Rolling 6-Month Cashflow
    story.append(Paragraph("ROLLING 6-MONTH CASHFLOW VS DISBURSEMENTS", styles["section"]))
    m_rows = [["Month", "Contributions (KES)", "Welfare Pool Disb.", "All Funds Disb.", "Net Welfare Flow"]]
    for m in snap["rolling_months"]:
        m_rows.append(
            [
                m["month_label"],
                f"{m['contributions_kes']:,.2f}",
                f"{m['welfare_disbursed_kes']:,.2f}",
                f"{m['all_disbursed_kes']:,.2f}",
                f"{m['net_flow_kes']:,.2f}",
            ]
        )
    rt = snap["rolling_totals"]
    m_rows.append(
        [
            "6-Month Total",
            f"{rt['contributions_kes']:,.2f}",
            f"{rt['welfare_disbursed_kes']:,.2f}",
            f"{rt['all_disbursed_kes']:,.2f}",
            f"{rt['net_flow_kes']:,.2f}",
        ]
    )
    m_tbl = Table(m_rows, colWidths=[34 * mm, 38 * mm, 38 * mm, 38 * mm, CONTENT_W - 148 * mm])
    m_tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (-1, 0), HEX_CRIMSON_DEEP),
                ("TEXTCOLOR", (0, 0), (-1, 0), colors.white),
                ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold"),
                ("FONTNAME", (0, -1), (-1, -1), "Helvetica-Bold"),
                ("BACKGROUND", (0, -1), (-1, -1), colors.HexColor("#FEF2F2")),
                ("FONTSIZE", (0, 0), (-1, -1), 7.2),
                ("ALIGN", (1, 1), (-1, -1), "RIGHT"),
                ("GRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
                ("TOPPADDING", (0, 0), (-1, -1), 2),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 2),
            ]
        )
    )
    story.append(m_tbl)
    story.append(Spacer(1, 3 * mm))

    story.extend(
        build_signature_footer(
            left_label="Prepared by (Welfare Treasurer)",
            middle_label="Approved by (Senior Pastor / Chair)",
            note_text="RING-FENCE CERTIFICATION: The Church Welfare Pool & MMF balances above exclude all Sunday Tithes, Offertories, and Maintenance funds.",
            content_width=CONTENT_W,
        )
    )
    return render_single_page_a4(story, doc_title=f"CLWC Welfare Executive Report - {today.isoformat()}")


# ---------------------------------------------------------------------------
# Excel Export (`openpyxl` — Arial font, live formulas, explicit number formats)
# ---------------------------------------------------------------------------
FONT_HEADER = Font(name="Arial", size=10, bold=True, color="FFFFFF")
FONT_TITLE = Font(name="Arial", size=12, bold=True, color="7E1315")
FONT_INPUT = Font(name="Arial", size=10, color="0000FF")
FONT_FORMULA = Font(name="Arial", size=10, color="000000")
FONT_TOTAL = Font(name="Arial", size=10, bold=True, color="000000")
FILL_HEADER = PatternFill("solid", start_color="7E1315", end_color="7E1315")
FILL_TOTAL = PatternFill("solid", start_color="F8FAFC", end_color="F8FAFC")
THIN_BORDER = Border(
    left=Side(style="thin", color="CBD5E1"),
    right=Side(style="thin", color="CBD5E1"),
    top=Side(style="thin", color="CBD5E1"),
    bottom=Side(style="thin", color="CBD5E1"),
)
FMT_KES = '"KES "#,##0.00;("KES "#,##0.00);"-"'
FMT_DATE = "yyyy-mm-dd"
FMT_PCT = "0.0%"


def _autosize_sheet(ws) -> None:
    for col_cells in ws.columns:
        col_let = get_column_letter(col_cells[0].column)
        max_len = 12
        for cell in col_cells:
            val = str(cell.value or "")
            if not val.startswith("="):
                max_len = max(max_len, min(42, len(val) + 4))
        ws.column_dimensions[col_let].width = max_len


def _write_headers(ws, row_idx: int, headers: list[str]) -> None:
    for c_idx, h in enumerate(headers, start=1):
        cell = ws.cell(row=row_idx, column=c_idx, value=h)
        cell.font = FONT_HEADER
        cell.fill = FILL_HEADER
        cell.alignment = Alignment(horizontal="center", vertical="center")
        cell.border = THIN_BORDER


def generate_welfare_excel_workbook(*, as_of_date: date | None = None) -> bytes:
    """Export the full Pillar A Welfare & MMF Treasury data as a multi-sheet Excel workbook with live formulas."""
    cfg = ensure_welfare_defaults()
    today = as_of_date or timezone.localdate()
    snap = compute_welfare_dashboard_snapshot(as_of_date=today)

    wb = Workbook()
    ws_sum = wb.active
    ws_sum.title = "01_Executive_Summary"
    ws_sum["A1"] = "CLWC IPHCA - CHURCH WELFARE & MMF TREASURY REPORT (RING-FENCED)"
    ws_sum["A1"].font = FONT_TITLE
    ws_sum["A2"] = f"Generated on {today.isoformat()} | Source: Live CLWC Production Database"
    ws_sum["A2"].font = Font(name="Arial", size=9, italic=True, color="475569")

    _write_headers(ws_sum, 4, ["Metric", "Amount / Value", "Accounting Basis"])
    summary_rows = [
        ("Active Welfare Members", '=COUNTIFS(\'03_Members_Eligibility\'!F2:F500,"Active")', "Enrolled Active Welfare Members", "0"),
        ("Base Dues Collected (KES)", "='04_Contributions_Ledger'!F{c_tot}", "Sum of Base_Amount_KES", FMT_KES),
        ("Voluntary Top-Ups (KES)", "='04_Contributions_Ledger'!G{c_tot}", "Sum of TopUp_Amount_KES", FMT_KES),
        ("MMF Interest Earned (KES)", '=SUMIFS(\'05_MMF_Treasury\'!D2:D{m_last},\'05_MMF_Treasury\'!B2:B{m_last},"MMF Interest Earned")', "Posted MMF Interest statements", FMT_KES),
        ("Bank / MMF Charges (KES)", '=SUMIFS(\'05_MMF_Treasury\'!D2:D{m_last},\'05_MMF_Treasury\'!B2:B{m_last},"Bank/MMF Charge")', "Posted MMF transaction charges", FMT_KES),
        ("Welfare Pool Disbursements (KES)", '=SUMIFS(\'06_Events_Disbursements\'!I2:I500,\'06_Events_Disbursements\'!G2:G500,"Welfare Pool")', "Welfare Pool event spend", FMT_KES),
        ("Net Welfare Pool Balance (KES)", "=B6+B7+B8-B9-B10", "Base + TopUps + Interest - Charges - Welfare Disb.", FMT_KES),
        ("Current MMF Balance (KES)", "='05_MMF_Treasury'!E{m_tot}", "Sum of Signed MMF Impacts", FMT_KES),
        ("Operating Cash / M-PESA Float (KES)", '=B6+B7-SUMIFS(\'05_MMF_Treasury\'!D2:D{m_last},\'05_MMF_Treasury\'!B2:B{m_last},"MMF Deposit")+SUMIFS(\'05_MMF_Treasury\'!D2:D{m_last},\'05_MMF_Treasury\'!B2:B{m_last},"MMF Withdrawal")-B10', "Cash/M-PESA held outside MMF", FMT_KES),
        ("Double-Check Variance (KES)", "=B11-(B12+B13)", "Net Pool minus (MMF + Cash Float)", FMT_KES),
        ("6-Point System Health Score", snap["health_score"], "Out of 6 governance integrity checks", '0"/6"'),
    ]

    # Populate detail tabs first so we know exact total row numbers for cross-sheet formulas
    ws_set = wb.create_sheet("02_Settings")
    _write_headers(ws_set, 1, ["Tier / Rule", "Value", "Group Rep / Notes"])
    r = 2
    for t in WelfareTier.objects.all().order_by("sort_order", "name"):
        ws_set.cell(r, 1, t.name).font = FONT_FORMULA
        c_val = ws_set.cell(r, 2, float(t.monthly_rate_kes))
        c_val.font = FONT_INPUT
        c_val.number_format = FMT_KES
        ws_set.cell(r, 3, f"Rep: {t.group_rep} | {t.notes}").font = FONT_FORMULA
        r += 1
    rules = [
        ("Probation_Months", cfg.probation_months, "Months before claim eligibility"),
        ("Max_Arrears_Months", cfg.max_arrears_months, "Months behind before IN ARREARS"),
        ("Min_Voluntary_TopUp_Allowed", "Yes" if cfg.min_voluntary_topup_allowed else "No", "Voluntary top-up toggle"),
        ("Welfare_Start_Date", cfg.welfare_start_date.isoformat(), "Official launch date"),
        ("Default_Bereavement_Cap_KES", float(cfg.default_bereavement_cap_kes), "Max Welfare Pool bereavement cap"),
        ("Default_Wedding_Cap_KES", float(cfg.default_wedding_cap_kes), "Max Welfare Pool wedding cap"),
    ]
    for name, val, desc in rules:
        ws_set.cell(r, 1, name).font = FONT_FORMULA
        cv = ws_set.cell(r, 2, val)
        cv.font = FONT_INPUT
        if isinstance(val, float):
            cv.number_format = FMT_KES
        ws_set.cell(r, 3, desc).font = FONT_FORMULA
        r += 1

    # 03_Members & Eligibility
    ws_mem = wb.create_sheet("03_Members_Eligibility")
    _write_headers(
        ws_mem,
        1,
        [
            "Member_ID",
            "Full_Name",
            "Phone",
            "Tier",
            "Join_Date",
            "Status",
            "Monthly_Rate_KES",
            "Months_Active",
            "Expected_Base_KES",
            "Base_Paid_KES",
            "TopUp_Paid_KES",
            "Arrears_KES",
            "Eligibility_Status",
        ],
    )
    elig_rows = compute_welfare_eligibility_rows(as_of_date=today, settings_obj=cfg)
    for idx, er in enumerate(elig_rows, start=2):
        ws_mem.cell(idx, 1, er.member_id).font = FONT_INPUT
        ws_mem.cell(idx, 2, er.full_name).font = FONT_INPUT
        ws_mem.cell(idx, 3, er.member.phone_number).font = FONT_INPUT
        ws_mem.cell(idx, 4, er.tier_name).font = FONT_INPUT
        cd = ws_mem.cell(idx, 5, er.join_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_mem.cell(idx, 6, er.status).font = FONT_INPUT
        cr = ws_mem.cell(idx, 7, float(er.monthly_rate_kes))
        cr.font = FONT_INPUT
        cr.number_format = FMT_KES
        ws_mem.cell(idx, 8, er.months_since_join).font = FONT_INPUT
        ce = ws_mem.cell(idx, 9, f"=G{idx}*H{idx}")
        ce.font = FONT_FORMULA
        ce.number_format = FMT_KES
        cb = ws_mem.cell(idx, 10, float(er.total_base_paid_kes))
        cb.font = FONT_INPUT
        cb.number_format = FMT_KES
        ct = ws_mem.cell(idx, 11, float(er.total_topup_kes))
        ct.font = FONT_INPUT
        ct.number_format = FMT_KES
        ca = ws_mem.cell(idx, 12, f'=IF(F{idx}<>"Active",0,MAX(0,I{idx}-J{idx}))')
        ca.font = FONT_FORMULA
        ca.number_format = FMT_KES
        ws_mem.cell(idx, 13, er.eligibility_status).font = FONT_FORMULA

    # 04_Contributions_Ledger
    ws_con = wb.create_sheet("04_Contributions_Ledger")
    _write_headers(
        ws_con,
        1,
        [
            "Receipt_No",
            "Payment_Date",
            "Member_ID",
            "Member_Name",
            "Month_Covered",
            "Base_Amount_KES",
            "TopUp_Amount_KES",
            "Total_Paid_KES",
            "Payment_Method",
            "Transaction_Ref",
            "Payment_Status",
            "Recorded_By",
        ],
    )
    contribs = list(WelfareContribution.objects.filter(is_voided=False).select_related("member").order_by("payment_date", "id"))
    for idx, c in enumerate(contribs, start=2):
        ws_con.cell(idx, 1, c.receipt_no).font = FONT_INPUT
        cd = ws_con.cell(idx, 2, c.payment_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_con.cell(idx, 3, c.member.member_id).font = FONT_INPUT
        ws_con.cell(idx, 4, c.member.full_name).font = FONT_INPUT
        ws_con.cell(idx, 5, c.month_covered).font = FONT_INPUT
        cb = ws_con.cell(idx, 6, float(c.base_amount_kes))
        cb.font = FONT_INPUT
        cb.number_format = FMT_KES
        ct = ws_con.cell(idx, 7, float(c.topup_amount_kes))
        ct.font = FONT_INPUT
        ct.number_format = FMT_KES
        ctot = ws_con.cell(idx, 8, f"=F{idx}+G{idx}")
        ctot.font = FONT_FORMULA
        ctot.number_format = FMT_KES
        ws_con.cell(idx, 9, c.payment_method).font = FONT_INPUT
        ws_con.cell(idx, 10, c.transaction_ref).font = FONT_INPUT
        ws_con.cell(idx, 11, c.compute_payment_status(cfg)).font = FONT_FORMULA
        ws_con.cell(idx, 12, c.recorded_by).font = FONT_INPUT
    c_tot = max(2, len(contribs) + 2)
    if len(contribs) == 0:
        for col_i in (6, 7, 8):
            z = ws_con.cell(2, col_i, 0.0)
            z.number_format = FMT_KES
        c_tot = 3
    ws_con.cell(c_tot, 1, "TOTAL").font = FONT_TOTAL
    for col_i, col_let in ((6, "F"), (7, "G"), (8, "H")):
        tc = ws_con.cell(c_tot, col_i, f"=SUM({col_let}2:{col_let}{c_tot - 1})")
        tc.font = FONT_TOTAL
        tc.fill = FILL_TOTAL
        tc.number_format = FMT_KES

    # 05_MMF_Treasury
    ws_mmf = wb.create_sheet("05_MMF_Treasury")
    _write_headers(
        ws_mmf,
        1,
        ["Txn_Date", "Txn_Type", "Reference", "Amount_KES", "Signed_MMF_Impact", "Running_MMF_Balance", "Approved_By"],
    )
    mmf_rows, _, _ = get_mmf_ledger_with_running_balance()
    for idx, mr in enumerate(mmf_rows, start=2):
        t = mr.txn
        cd = ws_mmf.cell(idx, 1, t.txn_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_mmf.cell(idx, 2, t.txn_type).font = FONT_INPUT
        ws_mmf.cell(idx, 3, t.reference).font = FONT_INPUT
        ca = ws_mmf.cell(idx, 4, float(t.amount_kes))
        ca.font = FONT_INPUT
        ca.number_format = FMT_KES
        cs = ws_mmf.cell(
            idx,
            5,
            f'=IF(OR(B{idx}="MMF Deposit",B{idx}="MMF Interest Earned"),D{idx},-D{idx})',
        )
        cs.font = FONT_FORMULA
        cs.number_format = FMT_KES
        cr = ws_mmf.cell(idx, 6, f"=SUM($E$2:E{idx})")
        cr.font = FONT_FORMULA
        cr.number_format = FMT_KES
        ws_mmf.cell(idx, 7, t.approved_by).font = FONT_INPUT
    m_tot = max(2, len(mmf_rows) + 2)
    if len(mmf_rows) == 0:
        z = ws_mmf.cell(2, 5, 0.0)
        z.number_format = FMT_KES
        m_tot = 3
    ws_mmf.cell(m_tot, 1, "CURRENT MMF BALANCE").font = FONT_TOTAL
    tm = ws_mmf.cell(m_tot, 5, f"=SUM(E2:E{m_tot - 1})")
    tm.font = FONT_TOTAL
    tm.fill = FILL_TOTAL
    tm.number_format = FMT_KES

    # 06_Events_Disbursements
    ws_dis = wb.create_sheet("06_Events_Disbursements")
    _write_headers(
        ws_dis,
        1,
        [
            "Event_ID",
            "Disbursement_Date",
            "Event_Type",
            "Member_or_Person",
            "Beneficiary_Name",
            "Beneficiary_Type",
            "Fund_Source",
            "Expense_Category",
            "Amount_KES",
            "Cap_Check",
            "Approved_By",
        ],
    )
    disb_rows, _ = get_disbursements_with_cap_check(settings_obj=cfg)
    for idx, dr in enumerate(disb_rows, start=2):
        d = dr.disbursement
        ws_dis.cell(idx, 1, d.event_id).font = FONT_INPUT
        cd = ws_dis.cell(idx, 2, d.disbursement_date)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_dis.cell(idx, 3, d.event_type).font = FONT_INPUT
        ws_dis.cell(idx, 4, d.display_member_name).font = FONT_INPUT
        ws_dis.cell(idx, 5, d.beneficiary_name).font = FONT_INPUT
        ws_dis.cell(idx, 6, d.beneficiary_type).font = FONT_INPUT
        ws_dis.cell(idx, 7, d.fund_source).font = FONT_INPUT
        ws_dis.cell(idx, 8, d.expense_category).font = FONT_INPUT
        ca = ws_dis.cell(idx, 9, float(d.amount_kes))
        ca.font = FONT_INPUT
        ca.number_format = FMT_KES
        ws_dis.cell(idx, 10, dr.cap_check).font = FONT_FORMULA
        ws_dis.cell(idx, 11, d.approved_by).font = FONT_INPUT
    if disb_rows:
        dt_row = len(disb_rows) + 2
        ws_dis.cell(dt_row, 1, "TOTAL DISBURSED").font = FONT_TOTAL
        td = ws_dis.cell(dt_row, 9, f"=SUM(I2:I{dt_row - 1})")
        td.font = FONT_TOTAL
        td.fill = FILL_TOTAL
        td.number_format = FMT_KES

    # 07_Dependants
    ws_dep = wb.create_sheet("07_Dependants")
    _write_headers(ws_dep, 1, ["Dependant_ID", "Member_ID", "Member_Name", "Dependant_Name", "Relationship", "Date_Added", "Notes"])
    for idx, dep in enumerate(Dependant.objects.select_related("member").order_by("dependant_id"), start=2):
        ws_dep.cell(idx, 1, dep.dependant_id).font = FONT_INPUT
        ws_dep.cell(idx, 2, dep.member.member_id).font = FONT_INPUT
        ws_dep.cell(idx, 3, dep.member.full_name).font = FONT_INPUT
        ws_dep.cell(idx, 4, dep.dependant_name).font = FONT_INPUT
        ws_dep.cell(idx, 5, dep.relationship).font = FONT_INPUT
        cd = ws_dep.cell(idx, 6, dep.date_added)
        cd.font = FONT_INPUT
        cd.number_format = FMT_DATE
        ws_dep.cell(idx, 7, dep.notes).font = FONT_INPUT

    # Finish 01_Executive_Summary with exact formula references
    m_last = max(2, m_tot - 1)
    for offset, (label, val, basis, num_fmt) in enumerate(summary_rows, start=5):
        ws_sum.cell(offset, 1, label).font = FONT_TOTAL if "Net " in label or "Variance" in label else FONT_FORMULA
        resolved_val = (
            val.format(c_tot=c_tot, m_tot=m_tot, m_last=m_last)
            if isinstance(val, str) and "{" in val
            else val
        )
        vc = ws_sum.cell(offset, 2, resolved_val)
        vc.font = (
            FONT_FORMULA
            if isinstance(resolved_val, str) and resolved_val.startswith("=")
            else FONT_INPUT
        )
        vc.number_format = num_fmt
        ws_sum.cell(offset, 3, basis).font = FONT_FORMULA
        for col_i in (1, 2, 3):
            ws_sum.cell(offset, col_i).border = THIN_BORDER

    for ws in wb.worksheets:
        _autosize_sheet(ws)

    out = io.BytesIO()
    wb.save(out)
    return out.getvalue()
