"""Context processor providing global navigation permissions & live 6-Point System Health badge."""

from __future__ import annotations

from apps.core.permissions import (
    can_manage_finances,
    can_manage_members,
    can_manage_pastoral_override,
    can_manage_settings,
    can_manage_sunday_services,
    get_user_role,
)
from apps.core.models import ChurchProfile


def church_navigation_context(request) -> dict:
    user = getattr(request, "user", None)
    if not user or not user.is_authenticated:
        return {"user_role": ""}

    # Lightweight health score check for persistent sidebar pill
    from apps.welfare.services import compute_welfare_dashboard_snapshot

    try:
        welfare_snap = compute_welfare_dashboard_snapshot()
        health_score = welfare_snap["health_score"]
        has_stmt_var = welfare_snap["has_statement_variance"]
    except Exception:
        health_score = 6
        has_stmt_var = False

    return {
        "church_profile": ChurchProfile.load(),
        "user_role": get_user_role(user),
        "perm_finances": can_manage_finances(user),
        "perm_members": can_manage_members(user),
        "perm_sunday_services": can_manage_sunday_services(user),
        "perm_pastoral_override": can_manage_pastoral_override(user),
        "perm_settings": can_manage_settings(user),
        "sidebar_health_score": health_score,
        "sidebar_has_variance": has_stmt_var,
    }
