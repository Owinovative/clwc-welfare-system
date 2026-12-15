"""Immutable AuditLog serialization and recording utilities."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any

from django.db.models import Model

from .models import AuditLog
from .permissions import get_user_role


def _serialize_val(value: Any) -> Any:
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, (date, datetime)):
        return value.isoformat()
    if isinstance(value, Model):
        return str(value)
    if isinstance(value, dict):
        return {str(k): _serialize_val(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [_serialize_val(v) for v in value]
    return value


def snapshot_instance(instance: Model, fields: list[str]) -> dict[str, Any]:
    data: dict[str, Any] = {}
    for field in fields:
        data[field] = _serialize_val(getattr(instance, field, None))
    return data


def diff_snapshots(before: dict[str, Any], after: dict[str, Any]) -> dict[str, dict[str, Any]]:
    diff: dict[str, dict[str, Any]] = {}
    for key, after_val in after.items():
        before_val = before.get(key)
        if before_val != after_val:
            diff[key] = {"from": before_val, "to": after_val}
    return diff


def get_client_ip(request) -> str | None:
    if request is None:
        return None
    xff = request.META.get("HTTP_X_FORWARDED_FOR")
    if xff:
        return xff.split(",")[0].strip()
    return request.META.get("REMOTE_ADDR")


def record_audit_log(
    *,
    user,
    action: str,
    instance: Model | None = None,
    model_name: str = "",
    object_id: str = "",
    object_repr: str = "",
    changes: dict[str, Any] | None = None,
    fund_pillar: str = AuditLog.FundPillar.SHARED,
    request=None,
) -> AuditLog:
    actual_user = user if (user and getattr(user, "is_authenticated", False)) else None
    username = actual_user.get_username() if actual_user else "system"
    role = get_user_role(actual_user) if actual_user else "System / CLI"

    resolved_model = model_name or (instance.__class__.__name__ if instance is not None else "System")
    resolved_id = object_id or (str(instance.pk) if (instance is not None and instance.pk is not None) else "")
    resolved_repr = object_repr or (str(instance) if instance is not None else resolved_model)

    return AuditLog.objects.create(
        user=actual_user,
        username_snapshot=username,
        role_snapshot=role,
        action=action,
        fund_pillar=fund_pillar,
        model_name=resolved_model,
        object_id=resolved_id,
        object_repr=resolved_repr[:255],
        changes_json=_serialize_val(changes or {}),
        ip_address=get_client_ip(request),
    )
