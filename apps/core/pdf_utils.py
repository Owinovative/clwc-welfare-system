"""Lightweight pure-Python ReportLab 1-Page A4 PDF helpers (safe for Render 512 MB RAM)."""

from __future__ import annotations

import io
from pathlib import Path
from xml.sax.saxutils import escape

from django.conf import settings
from PIL import Image as PILImage
from reportlab.lib import colors
from reportlab.lib.pagesizes import A4
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import (
    BaseDocTemplate,
    Frame,
    Image,
    KeepInFrame,
    PageTemplate,
    Paragraph,
    Spacer,
    Table,
    TableStyle,
)

# Brand palette matching CLWC IPHCA emblem
HEX_CRIMSON = colors.HexColor("#7E1315")
HEX_CRIMSON_DEEP = colors.HexColor("#580D0E")
HEX_EMERALD = colors.HexColor("#0F6A52")
HEX_EMERALD_DEEP = colors.HexColor("#094837")
HEX_NAVY = colors.HexColor("#142033")
HEX_GOLD = colors.HexColor("#C68E17")
HEX_BORDER = colors.HexColor("#CBD5E1")
HEX_SURFACE_ALT = colors.HexColor("#F8FAFC")
HEX_INK = colors.HexColor("#0F172A")
HEX_MUTED = colors.HexColor("#475569")

HEX_GREEN_BG = colors.HexColor("#DCFCE7")
HEX_GREEN_FG = colors.HexColor("#166534")
HEX_AMBER_BG = colors.HexColor("#FEF3C7")
HEX_AMBER_FG = colors.HexColor("#92400E")
HEX_RED_BG = colors.HexColor("#FEE2E2")
HEX_RED_FG = colors.HexColor("#991B1B")


def fmt_kes(amount) -> str:
    if amount is None:
        return "Not Entered"
    return f"KES {amount:,.2f}"


def status_badge_colors(status_text: str) -> tuple[colors.Color, colors.Color]:
    norm = (status_text or "").upper()
    if norm in {
        "ELIGIBLE",
        "ELIGIBLE (OVERRIDE)",
        "ACTIVE",
        "FULL",
        "WITH TOP-UP",
        "WITHIN CAP",
        "OK",
        "BALANCED",
    }:
        return HEX_GREEN_BG, HEX_GREEN_FG
    if norm in {"PROBATION", "PARTIAL", "MISSING REF"}:
        return HEX_AMBER_BG, HEX_AMBER_FG
    return HEX_RED_BG, HEX_RED_FG


def get_pdf_styles() -> dict[str, ParagraphStyle]:
    base = getSampleStyleSheet()
    return {
        "church_name": ParagraphStyle(
            "ChurchName",
            parent=base["Normal"],
            fontName="Times-Bold",
            fontSize=13.5,
            leading=16,
            textColor=colors.white,
        ),
        "doc_title": ParagraphStyle(
            "DocTitle",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=9.5,
            leading=12,
            textColor=colors.HexColor("#FDE68A"),
        ),
        "doc_subtitle": ParagraphStyle(
            "DocSubtitle",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.8,
            leading=10,
            textColor=colors.HexColor("#E2E8F0"),
        ),
        "section": ParagraphStyle(
            "SectionHeading",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=8.5,
            leading=11,
            textColor=HEX_NAVY,
            spaceBefore=4,
            spaceAfter=2,
        ),
        "cell": ParagraphStyle(
            "CellBody",
            parent=base["Normal"],
            fontName="Helvetica",
            fontSize=7.8,
            leading=10,
            textColor=HEX_INK,
        ),
        "cell_bold": ParagraphStyle(
            "CellBold",
            parent=base["Normal"],
            fontName="Helvetica-Bold",
            fontSize=7.8,
            leading=10,
            textColor=HEX_INK,
        ),
        "note": ParagraphStyle(
            "FooterNote",
            parent=base["Normal"],
            fontName="Helvetica-Oblique",
            fontSize=7.3,
            leading=9.5,
            textColor=HEX_MUTED,
        ),
    }


def _load_logo_flowable(max_height_mm: float = 18.0) -> Image | Paragraph:
    logo_path = Path(settings.BASE_DIR) / "static" / "images" / "clwc-logo.jpeg"
    if logo_path.exists():
        try:
            with PILImage.open(logo_path) as im:
                w, h = im.size
            target_h = max_height_mm * mm
            target_w = target_h * (w / h)
            return Image(str(logo_path), width=target_w, height=target_h)
        except Exception:
            pass
    styles = get_pdf_styles()
    return Paragraph("CLWC<br/>IPHCA", styles["cell_bold"])


def build_letterhead_table(
    *,
    title: str,
    subtitle: str,
    accent_color: colors.Color = HEX_CRIMSON_DEEP,
    content_width: float = 186 * mm,
) -> Table:
    styles = get_pdf_styles()
    from .models import ChurchProfile

    profile = ChurchProfile.load()
    logo = _load_logo_flowable(max_height_mm=17.0)
    church_name = (profile.church_name or "Christian Life Worship Centre - IPHCA").replace("—", "-")
    contact = " · ".join(part for part in [profile.sanctuary_location, profile.phone_contact, profile.email_contact] if part)
    text_block = [
        Paragraph(church_name.upper(), styles["church_name"]),
        Paragraph(title, styles["doc_title"]),
        Paragraph(subtitle, styles["doc_subtitle"]),
    ]
    if contact:
        text_block.append(Paragraph(contact, styles["doc_subtitle"]))
    logo_col_w = 22 * mm
    tbl = Table(
        [[logo, text_block]],
        colWidths=[logo_col_w, content_width - logo_col_w],
    )
    tbl.setStyle(
        TableStyle(
            [
                ("BACKGROUND", (0, 0), (0, 0), colors.white),
                ("BACKGROUND", (1, 0), (1, 0), accent_color),
                ("ALIGN", (0, 0), (0, 0), "CENTER"),
                ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                ("BOX", (0, 0), (-1, -1), 0.8, HEX_GOLD),
                ("LINEBELOW", (0, 0), (-1, -1), 1.6, HEX_GOLD),
                ("LEFTPADDING", (0, 0), (0, 0), 4),
                ("RIGHTPADDING", (0, 0), (0, 0), 4),
                ("TOPPADDING", (0, 0), (-1, -1), 5),
                ("BOTTOMPADDING", (0, 0), (-1, -1), 5),
                ("LEFTPADDING", (1, 0), (1, 0), 10),
                ("RIGHTPADDING", (1, 0), (1, 0), 10),
            ]
        )
    )
    return tbl


def build_signature_footer(
    *,
    left_label: str = "Prepared by (Treasurer)",
    middle_label: str = "Verified by (Pastor / Chair)",
    note_text: str = "",
    content_width: float = 186 * mm,
) -> list:
    styles = get_pdf_styles()
    from .models import ChurchProfile

    profile = ChurchProfile.load()
    if left_label == "Prepared by (Treasurer)" and profile.treasurer_name:
        left_label = f"Treasurer: {profile.treasurer_name}"
    if middle_label == "Verified by (Pastor / Chair)":
        signatory = profile.senior_pastor_name or profile.welfare_chair_name
        if signatory:
            middle_label = f"Pastor / Chair: {signatory}"
    elements = []
    if note_text:
        note_tbl = Table([[Paragraph(note_text, styles["note"])]], colWidths=[content_width])
        note_tbl.setStyle(
            TableStyle(
                [
                    ("BACKGROUND", (0, 0), (-1, -1), HEX_SURFACE_ALT),
                    ("BOX", (0, 0), (-1, -1), 0.5, HEX_BORDER),
                    ("LEFTPADDING", (0, 0), (-1, -1), 6),
                    ("RIGHTPADDING", (0, 0), (-1, -1), 6),
                    ("TOPPADDING", (0, 0), (-1, -1), 4),
                    ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
                ]
            )
        )
        elements.append(note_tbl)
        elements.append(Spacer(1, 3.5 * mm))

    leaders = [
        ("Senior Pastor", profile.senior_pastor_name),
        ("Treasurer", profile.treasurer_name),
        ("Welfare Chair", profile.welfare_chair_name),
        ("Church Secretary", profile.church_secretary_name),
    ]
    if any(name for _, name in leaders):
        leader_cells = [Paragraph(f"<b>{role}</b><br/>{escape(name or '________________')}", styles["note"]) for role, name in leaders]
        leaders_tbl = Table([leader_cells], colWidths=[content_width * 0.25] * 4)
        leaders_tbl.setStyle(TableStyle([
            ("BACKGROUND", (0, 0), (-1, -1), HEX_SURFACE_ALT),
            ("BOX", (0, 0), (-1, -1), 0.4, HEX_BORDER),
            ("INNERGRID", (0, 0), (-1, -1), 0.35, HEX_BORDER),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
            ("LEFTPADDING", (0, 0), (-1, -1), 4),
            ("RIGHTPADDING", (0, 0), (-1, -1), 4),
            ("TOPPADDING", (0, 0), (-1, -1), 4),
            ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
        ]))
        elements.extend([leaders_tbl, Spacer(1, 2 * mm)])

    sig_tbl = Table(
        [
            [
                f"{left_label}: ________________________",
                f"{middle_label}: ________________________",
                "Date: _______________",
            ]
        ],
        colWidths=[content_width * 0.40, content_width * 0.40, content_width * 0.20],
    )
    sig_tbl.setStyle(
        TableStyle(
            [
                ("FONTNAME", (0, 0), (-1, -1), "Helvetica-Bold"),
                ("FONTSIZE", (0, 0), (-1, -1), 7.6),
                ("TEXTCOLOR", (0, 0), (-1, -1), HEX_INK),
                ("ALIGN", (0, 0), (1, 0), "LEFT"),
                ("ALIGN", (2, 0), (2, 0), "RIGHT"),
                ("LEFTPADDING", (0, 0), (-1, -1), 0),
                ("RIGHTPADDING", (0, 0), (-1, -1), 0),
            ]
        )
    )
    elements.append(sig_tbl)
    return elements


def render_single_page_a4(story_flowables: list, *, doc_title: str = "CLWC IPHCA Official Statement") -> bytes:
    """Render flowables strictly onto 1 single A4 portrait page using KeepInFrame(mode='shrink')."""
    buf = io.BytesIO()
    margin_x = 12 * mm
    margin_y = 11 * mm
    page_w, page_h = A4
    avail_w = page_w - 2 * margin_x
    avail_h = page_h - 2 * margin_y

    doc = BaseDocTemplate(
        buf,
        pagesize=A4,
        leftMargin=margin_x,
        rightMargin=margin_x,
        topMargin=margin_y,
        bottomMargin=margin_y,
        title=doc_title,
        author="Christian Life Worship Centre - IPHCA",
    )
    frame = Frame(margin_x, margin_y, avail_w, avail_h, id="single_a4", leftPadding=0, rightPadding=0, topPadding=0, bottomPadding=0)
    doc.addPageTemplates([PageTemplate(id="OnePage", frames=[frame])])

    guarded = KeepInFrame(avail_w, avail_h, story_flowables, mode="shrink")
    doc.build([guarded])
    return buf.getvalue()
