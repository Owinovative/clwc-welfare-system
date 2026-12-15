"""Models for Pillar B: Sunday Service Contributions & General Church Maintenance.

Strictly ring-fenced at database and accounting levels from the Church Welfare Pool.
"""

from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import F, Q
from django.utils import timezone

from apps.core.models import VoidableFinancialRecord


def most_recent_sunday(ref_date: date | None = None) -> date:
    """Return `ref_date` if it is a Sunday, otherwise the immediately preceding Sunday."""
    d = ref_date or timezone.localdate()
    days_since_sunday = (d.weekday() + 1) % 7
    return d - timedelta(days=days_since_sunday)


class PaymentChannelChoices(models.TextChoices):
    MPESA = "M-PESA", "M-PESA"
    CASH = "Cash", "Cash"
    BANK_TRANSFER = "Bank Transfer", "Bank Transfer"


class TitheRecord(VoidableFinancialRecord):
    """Per-Person Tithe Ledger (`TitheRecord`)."""

    receipt_no = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    service_date = models.DateField(default=most_recent_sunday, db_index=True)
    member = models.ForeignKey(
        "core.Member",
        on_delete=models.PROTECT,
        related_name="tithe_records",
    )
    payment_method = models.CharField(
        max_length=30,
        choices=PaymentChannelChoices.choices,
        default=PaymentChannelChoices.MPESA,
    )
    transaction_ref = models.CharField(max_length=64, blank=True, db_index=True)
    amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    recorded_by = models.CharField(max_length=150)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-service_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["transaction_ref"],
                condition=~Q(transaction_ref=""),
                name="uniq_nonempty_tithe_txn_ref",
            ),
            models.CheckConstraint(
                condition=Q(amount_kes__gt=0),
                name="chk_tithe_amount_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["member", "service_date"], name="idx_tithe_member_date"),
        ]

    def __str__(self) -> str:
        return f"{self.receipt_no} — {self.member.full_name} (KES {self.amount_kes:,.2f})"

    @classmethod
    def generate_next_receipt_no(cls, for_date: date | None = None) -> str:
        d = for_date or most_recent_sunday()
        prefix = f"TTH-{d:%Y%m%d}-"
        existing = cls.objects.filter(receipt_no__startswith=prefix).values_list("receipt_no", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:03d}"

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()

        if self.payment_method in {
            PaymentChannelChoices.MPESA,
            PaymentChannelChoices.BANK_TRANSFER,
        } and not (self.transaction_ref or "").strip():
            errors["transaction_ref"] = (
                f"Transaction reference is mandatory for {self.payment_method} tithe entries."
            )

        if self.transaction_ref:
            qs = TitheRecord.objects.filter(transaction_ref__iexact=self.transaction_ref)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                errors["transaction_ref"] = (
                    f"Duplicate transaction reference '{self.transaction_ref}'. Each M-PESA/Bank tithe reference must be unique."
                )

        if self.amount_kes is not None and self.amount_kes <= Decimal("0.00"):
            errors["amount_kes"] = "Tithe amount must be greater than KES 0.00."

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs) -> None:
        if not self.receipt_no or not self.receipt_no.strip():
            self.receipt_no = self.generate_next_receipt_no(self.service_date)
        else:
            self.receipt_no = self.receipt_no.strip().upper()
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()
        super().save(*args, **kwargs)


class SundayServiceOffering(VoidableFinancialRecord):
    """Per-Sunday Bulk Service Offerings (`SundayServiceOffering`)."""

    class ServiceType(models.TextChoices):
        FIRST_SERVICE = "First Service", "First Service"
        SECOND_SERVICE = "Second Service", "Second Service"
        COMBINED_SERVICE = "Combined Sunday Service", "Combined Sunday Service"
        SPECIAL_MIDWEEK = "Special/Midweek Service", "Special/Midweek Service"

    SERVICE_SUFFIX_MAP = {
        ServiceType.FIRST_SERVICE: "S1",
        ServiceType.SECOND_SERVICE: "S2",
        ServiceType.COMBINED_SERVICE: "CMB",
        ServiceType.SPECIAL_MIDWEEK: "SPC",
    }

    service_code = models.CharField(max_length=36, unique=True, blank=True, db_index=True)
    service_date = models.DateField(default=most_recent_sunday, db_index=True)
    service_type = models.CharField(
        max_length=40,
        choices=ServiceType.choices,
        default=ServiceType.COMBINED_SERVICE,
    )
    attendance_count = models.PositiveIntegerField(null=True, blank=True)
    adults_count = models.PositiveIntegerField(default=0, blank=True)
    youth_count = models.PositiveIntegerField(default=0, blank=True)
    children_count = models.PositiveIntegerField(default=0, blank=True)
    visitors_count = models.PositiveIntegerField(default=0, blank=True)
    preacher_name = models.CharField(max_length=150, blank=True)
    sermon_topic = models.CharField(max_length=180, blank=True)

    offertory_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    love_offering_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    thanksgiving_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    special_offering_kes = models.DecimalField(
        max_digits=12, decimal_places=2, default=Decimal("0.00"), blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    special_offering_label = models.CharField(max_length=100, blank=True)
    total_offering_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )

    cash_amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    mpesa_bank_amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    mpesa_batch_ref = models.CharField(max_length=80, blank=True)
    counted_by_primary = models.CharField(max_length=150)
    counted_by_secondary = models.CharField(max_length=150)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-service_date", "service_code"]
        constraints = [
            models.CheckConstraint(
                condition=Q(offertory_kes__gte=0)
                & Q(love_offering_kes__gte=0)
                & Q(thanksgiving_kes__gte=0)
                & Q(special_offering_kes__gte=0)
                & Q(cash_amount_kes__gte=0)
                & Q(mpesa_bank_amount_kes__gte=0),
                name="chk_sunday_offering_nonnegative",
            ),
            models.CheckConstraint(
                condition=Q(
                    total_offering_kes=F("offertory_kes")
                    + F("love_offering_kes")
                    + F("thanksgiving_kes")
                    + F("special_offering_kes")
                ),
                name="chk_sunday_total_matches_components",
            ),
            models.CheckConstraint(
                condition=Q(
                    total_offering_kes=F("cash_amount_kes") + F("mpesa_bank_amount_kes")
                ),
                name="chk_sunday_channel_split_reconciled",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.service_code} — {self.service_type} (KES {self.total_offering_kes:,.2f})"

    @classmethod
    def generate_service_code(cls, service_date: date, service_type: str) -> str:
        tag = cls.SERVICE_SUFFIX_MAP.get(service_type, "SVC")
        base = f"SUN-{service_date:%Y-%m-%d}-{tag}"
        if not cls.objects.filter(service_code=base).exists():
            return base
        idx = 2
        while cls.objects.filter(service_code=f"{base}-{idx}").exists():
            idx += 1
        return f"{base}-{idx}"

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        off = self.offertory_kes or Decimal("0.00")
        love = self.love_offering_kes or Decimal("0.00")
        thx = self.thanksgiving_kes or Decimal("0.00")
        special = self.special_offering_kes or Decimal("0.00")
        computed_total = (off + love + thx + special).quantize(Decimal("0.01"))
        self.total_offering_kes = computed_total
        attendance_total = (self.adults_count or 0) + (self.youth_count or 0) + (self.children_count or 0) + (self.visitors_count or 0)
        if attendance_total:
            self.attendance_count = attendance_total

        cash = self.cash_amount_kes or Decimal("0.00")
        mpesa_bank = self.mpesa_bank_amount_kes or Decimal("0.00")
        channel_total = (cash + mpesa_bank).quantize(Decimal("0.01"))

        if computed_total != channel_total:
            diff = computed_total - channel_total
            errors["cash_amount_kes"] = (
                f"Channel reconciliation mismatch: Cash (KES {cash:,.2f}) + M-PESA/Bank (KES {mpesa_bank:,.2f}) "
                f"= KES {channel_total:,.2f}, which differs from Total Offering (KES {computed_total:,.2f}) by KES {diff:,.2f}."
            )

        p1 = (self.counted_by_primary or "").strip()
        p2 = (self.counted_by_secondary or "").strip()
        if p1 and p2 and p1.lower() == p2.lower():
            errors["counted_by_secondary"] = (
                "Dual-usher verification requires two distinct individuals for Primary and Secondary counters."
            )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs) -> None:
        self.offertory_kes = self.offertory_kes or Decimal("0.00")
        self.love_offering_kes = self.love_offering_kes or Decimal("0.00")
        self.thanksgiving_kes = self.thanksgiving_kes or Decimal("0.00")
        self.special_offering_kes = self.special_offering_kes or Decimal("0.00")
        self.cash_amount_kes = self.cash_amount_kes or Decimal("0.00")
        self.mpesa_bank_amount_kes = self.mpesa_bank_amount_kes or Decimal("0.00")
        self.total_offering_kes = (
            self.offertory_kes + self.love_offering_kes + self.thanksgiving_kes + self.special_offering_kes
        ).quantize(Decimal("0.01"))
        attendance_total = (self.adults_count or 0) + (self.youth_count or 0) + (self.children_count or 0) + (self.visitors_count or 0)
        if attendance_total:
            self.attendance_count = attendance_total

        if not self.service_code or not self.service_code.strip():
            self.service_code = self.generate_service_code(self.service_date, self.service_type)
        else:
            self.service_code = self.service_code.strip().upper()
        if self.mpesa_batch_ref:
            self.mpesa_batch_ref = self.mpesa_batch_ref.strip().upper()
        super().save(*args, **kwargs)


class ChurchMaintenanceExpense(VoidableFinancialRecord):
    """General Church Maintenance & Operations Expenditure (`ChurchMaintenanceExpense`)."""

    class Category(models.TextChoices):
        SANCTUARY_BUILDING = "Sanctuary & Building Maintenance", "Sanctuary & Building Maintenance"
        UTILITIES = "Electricity, Water & Utilities", "Electricity, Water & Utilities"
        SOUND_MEDIA = "Sound, Media & Instruments", "Sound, Media & Instruments"
        CLEANING_GROUNDS = "Cleaning & Grounds", "Cleaning & Grounds"
        RENT_RATES = "Rent & County Rates", "Rent & County Rates"
        PASTORAL_MINISTRY = "Pastoral & Ministry Support", "Pastoral & Ministry Support"
        COMMUNION_ALTAR = "Communion & Altar Supplies", "Communion & Altar Supplies"
        GUEST_HOSPITALITY = "Guest Ministry & Hospitality", "Guest Ministry & Hospitality"
        ADMIN_STATIONERY = "Administration & Stationery", "Administration & Stationery"
        MISCELLANEOUS = "Miscellaneous", "Miscellaneous"

    voucher_no = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    expense_date = models.DateField(default=timezone.localdate, db_index=True)
    category = models.CharField(
        max_length=64,
        choices=Category.choices,
        default=Category.SANCTUARY_BUILDING,
        db_index=True,
    )
    payee_vendor = models.CharField(max_length=150)
    description = models.CharField(max_length=255)
    payment_method = models.CharField(
        max_length=30,
        choices=PaymentChannelChoices.choices,
        default=PaymentChannelChoices.MPESA,
    )
    transaction_ref = models.CharField(max_length=64, blank=True, db_index=True)
    amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    approved_by = models.CharField(max_length=150)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-expense_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_kes__gt=0),
                name="chk_maint_expense_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.voucher_no} — {self.payee_vendor} (KES {self.amount_kes:,.2f})"

    @classmethod
    def generate_next_voucher_no(cls, for_date: date | None = None) -> str:
        d = for_date or timezone.localdate()
        prefix = f"MNT-{d:%Y%m%d}-"
        existing = cls.objects.filter(voucher_no__startswith=prefix).values_list("voucher_no", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:03d}"

    def clean(self) -> None:
        super().clean()
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()
        if self.amount_kes is not None and self.amount_kes <= Decimal("0.00"):
            raise ValidationError({"amount_kes": "Expense amount must be greater than KES 0.00."})

    def save(self, *args, **kwargs) -> None:
        if not self.voucher_no or not self.voucher_no.strip():
            self.voucher_no = self.generate_next_voucher_no(self.expense_date)
        else:
            self.voucher_no = self.voucher_no.strip().upper()
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()
        super().save(*args, **kwargs)


class SundayFundReconciliation(models.Model):
    """Real-world Cash / M-PESA / Bank float verification for the General Church Maintenance Fund."""

    actual_cash_float_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    actual_mpesa_bank_float_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    reconciliation_notes = models.CharField(max_length=255, blank=True)
    reconciled_by = models.CharField(max_length=150, blank=True)
    reconciled_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = "General Church Fund Float Reconciliation"

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "SundayFundReconciliation":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class ChurchProject(models.Model):
    class Status(models.TextChoices):
        ACTIVE = "Active", "Active"
        COMPLETED = "Completed", "Completed"
        PAUSED = "Paused", "Paused"

    name = models.CharField(max_length=160)
    code = models.CharField(max_length=24, unique=True, blank=True, db_index=True)
    description = models.CharField(max_length=500, blank=True)
    target_amount_kes = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal("0.00"), validators=[MinValueValidator(Decimal("0.00"))])
    start_date = models.DateField(default=timezone.localdate)
    target_date = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=16, choices=Status.choices, default=Status.ACTIVE, db_index=True)
    lead_coordinator = models.CharField(max_length=150, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-start_date", "name"]

    def save(self, *args, **kwargs):
        if not self.code:
            last = type(self).objects.order_by("-id").values_list("id", flat=True).first() or 0
            self.code = f"PRJ-{last + 1:03d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.code} — {self.name}"


class ProjectPledge(models.Model):
    project = models.ForeignKey(ChurchProject, on_delete=models.PROTECT, related_name="pledges")
    member = models.ForeignKey("core.Member", null=True, blank=True, on_delete=models.PROTECT, related_name="project_pledges")
    donor_name = models.CharField(max_length=150, blank=True)
    pledged_amount_kes = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    pledge_date = models.DateField(default=timezone.localdate)
    due_date = models.DateField(null=True, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-pledge_date", "id"]

    def clean(self):
        super().clean()
        if not self.member_id and not self.donor_name.strip():
            raise ValidationError({"donor_name": "Choose a congregant or enter the donor name."})

    def __str__(self):
        return f"{self.project.code} — {self.member or self.donor_name}: KES {self.pledged_amount_kes:,.2f}"


class ProjectContribution(VoidableFinancialRecord):
    project = models.ForeignKey(ChurchProject, on_delete=models.PROTECT, related_name="contributions")
    pledge = models.ForeignKey(ProjectPledge, null=True, blank=True, on_delete=models.SET_NULL, related_name="contributions")
    member = models.ForeignKey("core.Member", null=True, blank=True, on_delete=models.PROTECT, related_name="project_contributions")
    donor_name = models.CharField(max_length=150, blank=True)
    receipt_no = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    payment_date = models.DateField(default=timezone.localdate, db_index=True)
    payment_method = models.CharField(max_length=30, choices=PaymentChannelChoices.choices, default=PaymentChannelChoices.MPESA)
    transaction_ref = models.CharField(max_length=64, blank=True, db_index=True)
    amount_kes = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    recorded_by = models.CharField(max_length=150)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-payment_date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["transaction_ref"], condition=~Q(transaction_ref=""), name="uniq_project_txn_ref"),
            models.CheckConstraint(condition=Q(amount_kes__gt=0), name="chk_project_contrib_positive"),
        ]
        indexes = [models.Index(fields=["project", "payment_date"], name="idx_project_contrib_date")]

    def clean(self):
        super().clean()
        self.transaction_ref = self.transaction_ref.strip().upper()
        if not self.member_id and not self.donor_name.strip():
            raise ValidationError({"donor_name": "Choose a congregant or enter the donor name."})
        if not self.transaction_ref:
            raise ValidationError({"transaction_ref": "A unique transaction or cash receipt reference is required."})
        if self.pledge_id and self.project_id and self.pledge.project_id != self.project_id:
            raise ValidationError({"pledge": "The selected pledge belongs to a different project."})
        if self.transaction_ref:
            qs = type(self).objects.filter(transaction_ref__iexact=self.transaction_ref)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                raise ValidationError({"transaction_ref": "This transaction reference is already in use."})

    def save(self, *args, **kwargs):
        self.transaction_ref = self.transaction_ref.strip().upper()
        if not self.receipt_no:
            prefix = f"PRJ-{self.payment_date:%Y%m%d}-"
            last = type(self).objects.filter(receipt_no__startswith=prefix).count()
            self.receipt_no = f"{prefix}{last + 1:03d}"
        super().save(*args, **kwargs)

    def __str__(self):
        return f"{self.receipt_no} — KES {self.amount_kes:,.2f}"
