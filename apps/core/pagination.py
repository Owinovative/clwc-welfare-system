"""Shared paging and HTMX response helpers for ledger views."""

from __future__ import annotations

from django.core.paginator import Paginator
from django.http import HttpResponse
from django.shortcuts import redirect, render


PAGE_SIZES = (15, 25, 50)


def paginate(request, object_list, default: int = 15):
    """Return a bounded, forgiving page while accepting only supported page sizes."""
    try:
        requested_size = int(request.GET.get("per_page", default))
    except (TypeError, ValueError):
        requested_size = default
    per_page = requested_size if requested_size in PAGE_SIZES else default
    paginator = Paginator(object_list, per_page)
    page_obj = paginator.get_page(request.GET.get("page"))
    return page_obj, per_page


def has_active_filters(request) -> bool:
    return any(
        value.strip()
        for key, value in request.GET.items()
        if key not in {"page", "per_page"}
    )


def is_htmx_fragment(request) -> bool:
    """Ignore boosted requests because they expect a complete page shell."""
    return request.headers.get("HX-Request", "").lower() == "true" and request.headers.get(
        "HX-Boosted", ""
    ).lower() != "true"


def render_form_error(request, template_name: str, context: dict, form_id: str) -> HttpResponse:
    """Render the page and let HTMX select only the bound form back into its drawer."""
    response = render(request, template_name, context)
    if is_htmx_fragment(request):
        response["HX-Reselect"] = f"#{form_id}"
        response["HX-Retarget"] = f"#{form_id}"
        response["HX-Reswap"] = "outerHTML"
    return response


def redirect_after_form(request, view_name: str) -> HttpResponse:
    """Use a full-page redirect after HTMX form success, retaining PRG behavior."""
    if is_htmx_fragment(request):
        response = HttpResponse(status=204)
        from django.urls import reverse

        response["HX-Redirect"] = reverse(view_name)
        return response
    return redirect(view_name)
