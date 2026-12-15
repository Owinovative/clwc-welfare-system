"""Template filters for exact KES formatting and flat 2D status badges."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation

from django import template

register = template.Library()


@register.filter
def kes(value) -> str:
    if value is None or value == "":
        return "Not Entered"
    try:
        dec = Decimal(str(value))
        return f"KES {dec:,.2f}"
    except (InvalidOperation, ValueError, TypeError):
        return str(value)


@register.filter
def status_cls(value: str) -> str:
    norm = (str(value or "")).strip().upper()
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
        return "badge-green"
    if norm in {"PROBATION", "PARTIAL", "MISSING REF"}:
        return "badge-amber"
    if norm in {
        "IN ARREARS",
        "INACTIVE",
        "SUSPENDED",
        "DUPLICATE REF",
        "INVALID MEMBER",
        "TOP-UP BLOCKED",
        "OVER CAP",
        "MISSING REASON",
    }:
        return "badge-red"
    return "badge-slate"
