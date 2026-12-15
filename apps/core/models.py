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
from datetime import timedelta


def latest_sunday_date():
    today = timezone.localdate()
    return today - timedelta(days=(today.weekday() + 1) % 7)


class RoleChoices(models.TextChoices):
    SUPER_ADMIN = "Super Admin", "Super Admin"
    TREASURER = "Treasurer", "Treasurer"
    SECRETARY = "Secretary", "Secretary"
    PASTOR_COMMITTEE = "Pastor / Committee", "Pastor / Committee"


class ChurchProfile(models.Model):
    """The one editable identity and payment profile for CLWC IPHCA."""

    church_name = models.CharField(max_length=180, default="Christian Life Worship Centre — IPHCA")
    motto_or_tagline = models.CharField(max_length=180, blank=True)
    sanctuary_location = models.CharField(max_length=180, blank=True)
    phone_contact = models.CharField(max_length=40, blank=True)
    email_contact = models.EmailField(blank=True)
    welfare_paybill_or_till = models.CharField(max_length=80, blank=True)
    welfare_account_name = models.CharField(max_length=100, blank=True)
    church_paybill_or_till = models.CharField(max_length=80, blank=True)
    church_account_name = models.CharField(max_length=100, blank=True)
    senior_pastor_name = models.CharField(max_length=150, blank=True)
    treasurer_name = models.CharField(max_length=150, blank=True)
    welfare_chair_name = models.CharField(max_length=150, blank=True)
    church_secretary_name = models.CharField(max_length=150, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "Church Profile"

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls):
        profile, _ = cls.objects.get_or_create(pk=1)
        return profile

    def __str__(self):
        return self.church_name


class VoidableFinancialRecord(models.Model):
    """Shared reversal metadata for financial entries; source rows remain immutable in history."""

    is_voided = models.BooleanField(default=False, db_index=True)
    voided_at = models.DateTimeField(null=True, blank=True)
    voided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL, null=True, blank=True,
        on_delete=models.SET_NULL, related_name="+",
    )
    void_reason = models.CharField(max_length=255, blank=True)

    class Meta:
        abstract = True

    def clean(self):
        super().clean()
        if self.is_voided and not self.void_reason.strip():
            raise ValidationError({"void_reason": "A reason is required to void a financial record."})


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

    MINISTRY_CHOICES = [
        ("General", "General"), ("Choir & Praise", "Choir & Praise"),
        ("Ushers & Protocol", "Ushers & Protocol"), ("Youth Ministry", "Youth Ministry"),
        ("Men's Fellowship", "Men's Fellowship"), ("Ladies Fellowship", "Ladies Fellowship"),
        ("Sunday School", "Sunday School"), ("Media & Sound", "Media & Sound"),
        ("Intercessory", "Intercessory"), ("Elders & Deacons", "Elders & Deacons"),
    ]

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
    ministry_department = models.CharField(max_length=80, blank=True, default="General", choices=MINISTRY_CHOICES)
    date_of_birth = models.DateField(null=True, blank=True)
    marital_status = models.CharField(max_length=20, blank=True, default="", choices=[("", "Not recorded"), ("Single", "Single"), ("Married", "Married"), ("Widowed", "Widowed"), ("Other", "Other")])
    baptism_status = models.CharField(max_length=20, default="Unknown", choices=[("Baptized", "Baptized"), ("In Class", "In Class"), ("Not Yet", "Not Yet"), ("Unknown", "Unknown")])
    residential_area = models.CharField(max_length=100, blank=True)
    emergency_contact_name = models.CharField(max_length=150, blank=True)
    emergency_contact_phone = models.CharField(max_length=30, blank=True)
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


class VisitorRecord(models.Model):
    class FollowUpStatus(models.TextChoices):
        NEW = "New", "New"
        CONTACTED = "Contacted", "Contacted"
        HOME_VISITED = "Home Visited", "Home Visited"
        JOINED = "Joined Church", "Joined Church"
        RELOCATED = "Relocated", "Relocated"

    visit_date = models.DateField(default=latest_sunday_date, db_index=True)
    full_name = models.CharField(max_length=150)
    phone_number = models.CharField(max_length=30, blank=True)
    residential_area = models.CharField(max_length=100, blank=True)
    invited_by = models.CharField(max_length=150, blank=True)
    prayer_or_need_note = models.CharField(max_length=255, blank=True)
    assigned_to = models.CharField(max_length=150, blank=True)
    follow_up_status = models.CharField(max_length=24, choices=FollowUpStatus.choices, default=FollowUpStatus.NEW, db_index=True)
    linked_member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="visitor_records")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-visit_date", "full_name"]
        indexes = [models.Index(fields=["follow_up_status", "visit_date"], name="idx_visitor_status_date")]

    def __str__(self):
        return f"{self.full_name} — {self.visit_date}"


class ChurchAsset(models.Model):
    class Category(models.TextChoices):
        SOUND = "Sound & Media", "Sound & Media"
        INSTRUMENTS = "Musical Instruments", "Musical Instruments"
        FURNITURE = "Furniture & Sanctuary", "Furniture & Sanctuary"
        TENTS = "Tents & Catering", "Tents & Catering"
        IT = "IT & Office", "IT & Office"
        LAND = "Land & Buildings", "Land & Buildings"
        VEHICLES = "Vehicles", "Vehicles"
        OTHER = "Other", "Other"

    class Condition(models.TextChoices):
        GOOD = "Good", "Good"
        FAIR = "Fair", "Fair"
        REPAIR = "Needs Repair", "Needs Repair"
        OUT = "Out of Service", "Out of Service"
        DISPOSED = "Disposed", "Disposed"

    asset_code = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    name = models.CharField(max_length=180)
    category = models.CharField(max_length=40, choices=Category.choices, default=Category.OTHER, db_index=True)
    quantity = models.PositiveIntegerField(default=1)
    condition = models.CharField(max_length=24, choices=Condition.choices, default=Condition.GOOD, db_index=True)
    purchase_date = models.DateField(null=True, blank=True)
    estimated_value_kes = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"))
    location_or_custodian = models.CharField(max_length=150, blank=True)
    serial_or_notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["asset_code", "name"]

    def save(self, *args, **kwargs):
        if not self.asset_code:
            last = type(self).objects.order_by("-id").values_list("id", flat=True).first() or 0
            self.asset_code = f"AST-{last + 1:03d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.asset_code} — {self.name}"


class PastoralCareRecord(models.Model):
    CARE_TYPES = [(v, v) for v in (
        "Sick / Hospital Visit", "Bereavement Support", "Home Visit", "Counseling",
        "New Baby / Dedication", "Wedding Prep", "Prayer Request", "Other",
    )]
    class Status(models.TextChoices):
        OPEN = "Open", "Open"
        IN_PROGRESS = "In Progress", "In Progress"
        RESOLVED = "Resolved", "Resolved"

    logged_date = models.DateField(default=timezone.localdate, db_index=True)
    member = models.ForeignKey(Member, null=True, blank=True, on_delete=models.SET_NULL, related_name="pastoral_care_records")
    person_name = models.CharField(max_length=150, blank=True)
    phone_number = models.CharField(max_length=30, blank=True)
    care_type = models.CharField(max_length=32, choices=CARE_TYPES, default="Prayer Request", db_index=True)
    summary = models.CharField(max_length=500)
    assigned_to = models.CharField(max_length=150, blank=True)
    follow_up_date = models.DateField(null=True, blank=True, db_index=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.OPEN, db_index=True)
    is_confidential = models.BooleanField(default=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["follow_up_date", "-logged_date"]

    def __str__(self):
        return self.person_name or str(self.member or "Pastoral care")


class ChurchAnnouncementEvent(models.Model):
    EVENT_TYPES = [(v, v) for v in (
        "Sunday Service", "Kesha / Vigil", "Committee Meeting", "Fellowship / Ministry",
        "Wedding", "Memorial / Funeral", "Crusade / Outreach", "Announcement",
    )]
    title = models.CharField(max_length=180)
    event_type = models.CharField(max_length=32, choices=EVENT_TYPES, default="Announcement", db_index=True)
    event_date = models.DateField(db_index=True)
    start_time = models.TimeField(null=True, blank=True)
    venue = models.CharField(max_length=180, blank=True)
    coordinator = models.CharField(max_length=150, blank=True)
    notes = models.CharField(max_length=500, blank=True)
    is_active = models.BooleanField(default=True, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["event_date", "start_time", "title"]

    def __str__(self):
        return self.title
