"""Template filters for exact KES formatting and flat 2D status badges."""

from __future__ import annotations

from decimal import Decimal, InvalidOperation
from django.template.defaultfilters import stringfilter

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


@register.filter
def wa_phone(value) -> str:
    """Normalize Kenyan mobile numbers for a WhatsApp click-to-chat link."""
    digits = "".join(ch for ch in str(value or "") if ch.isdigit())
    if digits.startswith("0") and len(digits) == 10:
        return "254" + digits[1:]
    if digits.startswith("254"):
        return digits
    return digits


@register.simple_tag(takes_context=True)
def querystring(context, **updates) -> str:
    """Return the current query string with selected keys replaced or removed."""
    request = context.get("request")
    if request is None:
        return ""
    params = request.GET.copy()
    for key, value in updates.items():
        if value is None or value == "":
            params.pop(key, None)
        else:
            params[key] = value
    return params.urlencode()
