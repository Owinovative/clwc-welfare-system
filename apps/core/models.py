"""Core models: RBAC UserProfile, Immutable AuditLog, Member/Congregant Directory, and Dependants."""

from __future__ import annotations

from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import Group
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import models
from django.db.models import Q
from django.db.models.functions import Lower
from django.utils import timezone


class RoleChoices(models.TextChoices):
    SUPER_ADMIN = "Super Admin", "Super Admin"
    TREASURER = "Treasurer", "Treasurer"
    SECRETARY = "Secretary", "Secretary"
    PASTOR_COMMITTEE = "Pastor / Committee", "Pastor / Committee"


class UserProfile(models.Model):
    user = models.OneToOneField(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name="profile",
    )
    role = models.CharField(
        max_length=40,
        choices=RoleChoices.choices,
        default=RoleChoices.PASTOR_COMMITTEE,
        db_index=True,
    )
    title = models.CharField(max_length=100, blank=True)
    phone_number = models.CharField(max_length=30, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["user__username"]

    def __str__(self) -> str:
        return f"{self.user.get_full_name() or self.user.username} ({self.effective_role})"

    @property
    def effective_role(self) -> str:
        if self.user.is_superuser:
            return RoleChoices.SUPER_ADMIN
        return self.role

    def sync_group_membership(self) -> None:
        """Keep Django Group membership synchronized with UserProfile.role."""
        role_names = [choice[0] for choice in RoleChoices.choices]
        target_role = RoleChoices.SUPER_ADMIN if self.user.is_superuser else self.role
        group, _ = Group.objects.get_or_create(name=target_role)
        other_groups = Group.objects.filter(name__in=role_names).exclude(pk=group.pk)
        self.user.groups.remove(*other_groups)
        self.user.groups.add(group)


class ImmutableAuditQuerySet(models.QuerySet):
    def delete(self):
        raise PermissionDenied("AuditLog records are immutable and cannot be deleted.")

    def update(self, **kwargs):
        raise PermissionDenied("AuditLog records are immutable and cannot be modified.")


class AuditLog(models.Model):
    """Append-only immutable audit log for all financial and eligibility operations."""

    class FundPillar(models.TextChoices):
        WELFARE = "WELFARE", "Church Welfare & MMF"
        SUNDAY = "SUNDAY_MAINTENANCE", "Sunday Service & Maintenance"
        SHARED = "SHARED", "Shared Directory & Governance"

    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="audit_logs",
    )
    username_snapshot = models.CharField(max_length=150, blank=True)
    role_snapshot = models.CharField(max_length=50, blank=True)
    action = models.CharField(max_length=40, db_index=True)
    fund_pillar = models.CharField(
        max_length=32,
        choices=FundPillar.choices,
        default=FundPillar.SHARED,
        db_index=True,
    )
    model_name = models.CharField(max_length=100, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, db_index=True)
    object_repr = models.CharField(max_length=255)
    changes_json = models.JSONField(default=dict)
    ip_address = models.GenericIPAddressField(null=True, blank=True)

    objects = ImmutableAuditQuerySet.as_manager()

    class Meta:
        ordering = ["-timestamp", "-id"]
        indexes = [
            models.Index(fields=["fund_pillar", "-timestamp"], name="idx_audit_pillar_ts"),
            models.Index(fields=["model_name", "object_id"], name="idx_audit_model_obj"),
        ]

    def __str__(self) -> str:
        actor = self.username_snapshot or "system"
        return f"[{self.timestamp:%Y-%m-%d %H:%M}] {actor} {self.action} {self.model_name}: {self.object_repr}"

    def save(self, *args, **kwargs) -> None:
        if self.pk is not None and AuditLog.objects.filter(pk=self.pk).exists():
            raise PermissionDenied("AuditLog records are immutable and cannot be updated.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise PermissionDenied("AuditLog records are immutable and cannot be deleted.")


class Member(models.Model):
    """Master Church Member & Congregant Directory (`02_Members` + General Congregants).

    - When `is_welfare_member=True`: enrolled in Church Welfare with `tier`, `join_date`,
      `status`, `pastoral_override`, and live eligibility/arrears computation.
    - When `is_welfare_member=False`: General Church Congregant / Visitor who can be
      selected for Per-Person Tithes in Pillar B without accruing welfare dues or arrears.
    """

    class Status(models.TextChoices):
        ACTIVE = "Active", "Active"
        INACTIVE = "Inactive", "Inactive"
        SUSPENDED = "Suspended", "Suspended"

    class PastoralOverride(models.TextChoices):
        NONE = "None", "None"
        FORCE_ELIGIBLE = "Force Eligible", "Force Eligible"

    member_id = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    full_name = models.CharField(max_length=150, unique=True, db_index=True)
    phone_number = models.CharField(max_length=30, blank=True, db_index=True)
    is_welfare_member = models.BooleanField(
        default=True,
        db_index=True,
        help_text="Enrolled in the Church Welfare Pool (uncheck for General Church Congregants who only pay Tithes).",
    )
    tier = models.ForeignKey(
        "welfare.WelfareTier",
        on_delete=models.PROTECT,
        null=True,
        blank=True,
        related_name="members",
    )
    join_date = models.DateField(default=timezone.localdate)
    status = models.CharField(
        max_length=20,
        choices=Status.choices,
        default=Status.ACTIVE,
        db_index=True,
    )
    pastoral_override = models.CharField(
        max_length=24,
        choices=PastoralOverride.choices,
        default=PastoralOverride.NONE,
    )
    override_reason = models.CharField(max_length=255, blank=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["member_id", "full_name"]
        constraints = [
            models.UniqueConstraint(
                Lower("full_name"),
                name="uniq_member_fullname_ci",
            ),
            models.UniqueConstraint(
                Lower("member_id"),
                name="uniq_member_id_ci",
            ),
        ]
        indexes = [
            models.Index(fields=["is_welfare_member", "status"], name="idx_member_welfare_status"),
        ]

    def __str__(self) -> str:
        return f"{self.full_name} ({self.member_id})"

    @property
    def monthly_rate(self) -> Decimal:
        if self.is_welfare_member and self.tier_id and self.tier:
            return self.tier.monthly_rate_kes
        return Decimal("0.00")

    @property
    def has_missing_override_reason(self) -> bool:
        return (
            self.is_welfare_member
            and self.pastoral_override == self.PastoralOverride.FORCE_ELIGIBLE
            and not self.override_reason.strip()
        )

    @property
    def record_check(self) -> str:
        if self.has_missing_override_reason:
            return "MISSING REASON"
        return "OK"

    @classmethod
    def generate_next_member_id(cls, is_welfare_member: bool = True) -> str:
        prefix = "CLWC-" if is_welfare_member else "CONG-"
        existing = cls.objects.filter(member_id__startswith=prefix).values_list("member_id", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:03d}"

    def clean(self) -> None:
        super().clean()
        if self.member_id:
            self.member_id = self.member_id.strip().upper()
        if self.full_name:
            self.full_name = " ".join(self.full_name.strip().split())
        if self.phone_number:
            self.phone_number = self.phone_number.strip()
        if self.override_reason:
            self.override_reason = self.override_reason.strip()

        errors: dict[str, str] = {}
        if self.full_name:
            qs_name = Member.objects.filter(full_name__iexact=self.full_name)
            if self.pk:
                qs_name = qs_name.exclude(pk=self.pk)
            if qs_name.exists():
                errors["full_name"] = "A member or congregant with this full name already exists."

        if self.member_id:
            qs_id = Member.objects.filter(member_id__iexact=self.member_id)
            if self.pk:
                qs_id = qs_id.exclude(pk=self.pk)
            if qs_id.exists():
                errors["member_id"] = "This Member ID is already assigned."

        if self.is_welfare_member:
            if not self.tier_id:
                errors["tier"] = "Select a Welfare Tier (Men, Ladies, or Youth) for enrolled Welfare Members."
            if (
                self.pastoral_override == self.PastoralOverride.FORCE_ELIGIBLE
                and not self.override_reason
            ):
                errors["override_reason"] = "An explicit reason is mandatory when Pastoral Override is set to Force Eligible."
        else:
            # Non-welfare general church congregants do not carry welfare overrides or tiers
            self.tier = None
            self.pastoral_override = self.PastoralOverride.NONE
            self.override_reason = ""

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs) -> None:
        if not self.member_id or not self.member_id.strip():
            self.member_id = self.generate_next_member_id(is_welfare_member=self.is_welfare_member)
        else:
            self.member_id = self.member_id.strip().upper()
        if self.full_name:
            self.full_name = " ".join(self.full_name.strip().split())
        super().save(*args, **kwargs)


class Dependant(models.Model):
    """Covered relatives linked to Welfare Members (`03_Dependants`)."""

    dependant_id = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    member = models.ForeignKey(
        Member,
        on_delete=models.CASCADE,
        related_name="dependants",
    )
    dependant_name = models.CharField(max_length=150)
    relationship = models.CharField(max_length=40, default="Child")
    date_added = models.DateField(default=timezone.localdate)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["dependant_id"]
        indexes = [
            models.Index(fields=["member", "relationship"], name="idx_dep_member_rel"),
        ]

    def __str__(self) -> str:
        return f"{self.dependant_name} ({self.relationship} of {self.member.full_name})"

    @classmethod
    def generate_next_dependant_id(cls) -> str:
        prefix = "DEP-"
        existing = cls.objects.filter(dependant_id__startswith=prefix).values_list("dependant_id", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:03d}"

    def clean(self) -> None:
        super().clean()
        if self.dependant_name:
            self.dependant_name = " ".join(self.dependant_name.strip().split())
        if self.member_id and not self.member.is_welfare_member:
            raise ValidationError(
                {"member": "Dependants can only be registered under enrolled Welfare Members."}
            )

    def save(self, *args, **kwargs) -> None:
        if not self.dependant_id or not self.dependant_id.strip():
            self.dependant_id = self.generate_next_dependant_id()
        else:
            self.dependant_id = self.dependant_id.strip().upper()
        if self.dependant_name:
            self.dependant_name = " ".join(self.dependant_name.strip().split())
        super().save(*args, **kwargs)
