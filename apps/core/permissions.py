"""Role-Based Access Control utilities and decorators."""

from __future__ import annotations

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied

from .models import RoleChoices, UserProfile


def get_user_role(user) -> str:
    if not user or not user.is_authenticated:
        return ""
    if user.is_superuser:
        return RoleChoices.SUPER_ADMIN
    try:
        return user.profile.effective_role
    except UserProfile.DoesNotExist:
        for role_val, _ in RoleChoices.choices:
            if user.groups.filter(name=role_val).exists():
                return role_val
        return RoleChoices.PASTOR_COMMITTEE


def can_manage_finances(user) -> bool:
    """Super Admin & Treasurer: full financial entry & reconciliation across both ring-fenced funds."""
    return get_user_role(user) in {RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER}


def can_manage_members(user) -> bool:
    """Super Admin, Treasurer & Secretary: create/edit members, congregants, and dependants."""
    return get_user_role(user) in {
        RoleChoices.SUPER_ADMIN,
        RoleChoices.TREASURER,
        RoleChoices.SECRETARY,
    }


def can_manage_sunday_services(user) -> bool:
    """Super Admin, Treasurer & Secretary: record per-Sunday service attendance and bulk offerings."""
    return get_user_role(user) in {
        RoleChoices.SUPER_ADMIN,
        RoleChoices.TREASURER,
        RoleChoices.SECRETARY,
    }


def can_manage_pastoral_override(user) -> bool:
    """Super Admin & Pastor / Committee: authorize or revoke pastoral Force Eligible overrides."""
    return get_user_role(user) in {
        RoleChoices.SUPER_ADMIN,
        RoleChoices.PASTOR_COMMITTEE,
    }


def can_manage_settings(user) -> bool:
    """Super Admin & Treasurer: update governance thresholds, tiers, and managed lookups."""
    return get_user_role(user) in {RoleChoices.SUPER_ADMIN, RoleChoices.TREASURER}


def role_required(*allowed_roles: str):
    """View decorator enforcing authentication and explicit role authorization."""

    def decorator(view_func):
        @wraps(view_func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())
            role = get_user_role(request.user)
            if role not in allowed_roles:
                raise PermissionDenied(
                    f"Your assigned role ({role}) is not authorized to perform this action."
                )
            return view_func(request, *args, **kwargs)

        return _wrapped

    return decorator
