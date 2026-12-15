"""Bootstrap management command: roles/groups, default welfare settings, and superuser."""

from __future__ import annotations

import os

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group, Permission
from django.core.management.base import BaseCommand
from django.db import transaction

from apps.core.audit import record_audit_log
from apps.core.models import AuditLog, RoleChoices, UserProfile
from apps.sunday.models import SundayFundReconciliation
from apps.welfare.models import ensure_welfare_defaults


class Command(BaseCommand):
    help = (
        "Initialize CLWC IPHCA roles/permissions, default Welfare & Sunday settings, "
        "and superuser from DJANGO_SUPERUSER_EMAIL and DJANGO_SUPERUSER_PASSWORD."
    )

    @transaction.atomic
    def handle(self, *args, **options) -> None:
        # 1. Seed default Welfare Settings, Tiers, Lookups & Sunday Reconciliation singleton
        ensure_welfare_defaults()
        SundayFundReconciliation.load()

        # 2. Create/sync RBAC Django Groups & Model Permissions
        all_perms = list(Permission.objects.select_related("content_type").all())
        role_codename_prefixes = {
            RoleChoices.SUPER_ADMIN: ("add_", "change_", "delete_", "view_"),
            RoleChoices.TREASURER: ("add_", "change_", "view_"),
            RoleChoices.SECRETARY: ("view_",),
            RoleChoices.PASTOR_COMMITTEE: ("view_",),
        }

        for role_val, _ in RoleChoices.choices:
            grp, _ = Group.objects.get_or_create(name=role_val)
            prefixes = role_codename_prefixes[role_val]
            matched = [p for p in all_perms if p.codename.startswith(prefixes)]
            if role_val == RoleChoices.SECRETARY:
                sec_extras = [
                    p
                    for p in all_perms
                    if p.content_type.model in {"member", "dependant", "sundayserviceoffering"}
                    and p.codename.startswith(("add_", "change_"))
                ]
                matched = list({p.pk: p for p in (matched + sec_extras)}.values())
            elif role_val == RoleChoices.PASTOR_COMMITTEE:
                pastor_extras = [
                    p
                    for p in all_perms
                    if p.content_type.model == "member" and p.codename.startswith("change_")
                ]
                matched = list({p.pk: p for p in (matched + pastor_extras)}.values())
            grp.permissions.set(matched)

        self.stdout.write(self.style.SUCCESS("Configured 4 church RBAC roles & group permissions."))

        # 3. Bootstrap Superuser from environment variables if supplied
        email = os.environ.get("DJANGO_SUPERUSER_EMAIL", "").strip()
        password = os.environ.get("DJANGO_SUPERUSER_PASSWORD", "").strip()
        username = os.environ.get("DJANGO_SUPERUSER_USERNAME", "").strip()

        if email and password:
            User = get_user_model()
            if not username:
                username = email.split("@")[0] or "admin"

            user = User.objects.filter(email__iexact=email).first() or User.objects.filter(username=username).first()
            created = False
            if user is None:
                user = User.objects.create_superuser(
                    username=username,
                    email=email,
                    password=password,
                )
                created = True
            else:
                user.email = email
                user.is_staff = True
                user.is_superuser = True
                user.set_password(password)
                user.save()

            profile, _ = UserProfile.objects.get_or_create(user=user)
            profile.role = RoleChoices.SUPER_ADMIN
            profile.title = profile.title or "System Super Administrator"
            profile.save()
            profile.sync_group_membership()

            record_audit_log(
                user=user,
                action="BOOTSTRAP_SUPERUSER" if created else "SYNC_SUPERUSER",
                instance=user,
                fund_pillar=AuditLog.FundPillar.SHARED,
                changes={"email": email, "role": RoleChoices.SUPER_ADMIN},
            )
            verb = "Created" if created else "Updated"
            self.stdout.write(self.style.SUCCESS(f"{verb} superuser '{user.username}' ({email})."))
        else:
            self.stdout.write(
                self.style.WARNING(
                    "DJANGO_SUPERUSER_EMAIL / DJANGO_SUPERUSER_PASSWORD not set; skipped superuser bootstrap."
                )
            )
