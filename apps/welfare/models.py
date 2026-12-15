"""Models for Pillar A: Church Welfare Pool & MMF Treasury.

Strictly ring-fenced from Sunday Service & General Church Maintenance.
100% parity with `reference/CLWC_Welfare_Production.xlsx`.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.core.validators import MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from apps.core.models import VoidableFinancialRecord

MONTH_COVERED_RE = re.compile(r"^\d{4}-(0[1-9]|1[0-2])$")

DEFAULT_TIERS = [
    ("Men", Decimal("250.00"), "Duke", "Default proposal (editable)", 1),
    ("Ladies", Decimal("250.00"), "Jackie", "Default proposal (editable)", 2),
    ("Youth", Decimal("150.00"), "Eli & Jemmy", "Reduced rate for students/unemployed", 3),
]

DEFAULT_LOOKUPS: dict[str, list[str]] = {
    "payment_method": ["M-PESA", "Cash", "Bank Transfer"],
    "event_type": ["Bereavement", "Wedding", "Medical/Special"],
    "expense_category": [
        "Direct Family Support",
        "Transport",
        "Food & Catering",
        "Venue/Logistics",
        "Miscellaneous",
    ],
    "fund_source": ["Welfare Pool", "Main Church Contribution", "Special Collection"],
    "beneficiary_type": ["Active Member", "Lapsed Member", "Non-Member Compassion"],
    "relationship": ["Spouse", "Child", "Father", "Mother", "Parent-in-Law", "Other"],
}

PROTECTED_LOOKUP_VALUES = {
    "M-PESA",
    "Cash",
    "Bank Transfer",
    "Bereavement",
    "Wedding",
    "Welfare Pool",
    "Main Church Contribution",
    "Special Collection",
    "Non-Member Compassion",
}


class WelfareTier(models.Model):
    """Editable Welfare Membership Tiers (`01_Settings` Table A)."""

    name = models.CharField(max_length=50, unique=True)
    monthly_rate_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    group_rep = models.CharField(max_length=120, blank=True)
    notes = models.CharField(max_length=255, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self) -> str:
        return f"{self.name} (KES {self.monthly_rate_kes:,.2f})"


class WelfareSettings(models.Model):
    """Singleton Welfare Governance Rules & Statement Reconciliation (`01_Settings` Table B & `08_Dashboard`)."""

    probation_months = models.PositiveSmallIntegerField(default=3)
    max_arrears_months = models.PositiveSmallIntegerField(default=2)
    min_voluntary_topup_allowed = models.BooleanField(default=True)
    welfare_start_date = models.DateField(default=date(2026, 12, 1))
    default_bereavement_cap_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("15000.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    default_wedding_cap_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("10000.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )

    # Real-World Statement Reconciliation inputs (`08_Dashboard` M15 & M16)
    actual_cash_on_hand_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        null=True,
        blank=True,
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    actual_mmf_balance_kes = models.DecimalField(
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
        verbose_name = "Welfare Governance Settings"
        verbose_name_plural = "Welfare Governance Settings"

    def __str__(self) -> str:
        return f"CLWC Welfare Settings (Start: {self.welfare_start_date}, Probation: {self.probation_months}m)"

    def save(self, *args, **kwargs) -> None:
        self.pk = 1
        super().save(*args, **kwargs)

    @classmethod
    def load(cls) -> "WelfareSettings":
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj


class LookupOption(models.Model):
    """Managed dropdown lookup options (`01_Settings` Table C)."""

    class Category(models.TextChoices):
        PAYMENT_METHOD = "payment_method", "Payment Method"
        EVENT_TYPE = "event_type", "Event Type"
        EXPENSE_CATEGORY = "expense_category", "Expense Category"
        FUND_SOURCE = "fund_source", "Fund Source"
        BENEFICIARY_TYPE = "beneficiary_type", "Beneficiary Type"
        RELATIONSHIP = "relationship", "Relationship"

    category = models.CharField(max_length=40, choices=Category.choices, db_index=True)
    value = models.CharField(max_length=80)
    is_active = models.BooleanField(default=True)
    is_system_default = models.BooleanField(default=False)
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ["category", "sort_order", "value"]
        constraints = [
            models.UniqueConstraint(
                fields=["category", "value"],
                name="uniq_welfare_lookup_category_value",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.get_category_display()}: {self.value}"


def ensure_welfare_defaults() -> WelfareSettings:
    """Idempotently seed default Welfare Settings, Tiers, and Lookup Options."""
    settings_obj = WelfareSettings.load()
    for name, rate, rep, notes, order in DEFAULT_TIERS:
        WelfareTier.objects.get_or_create(
            name=name,
            defaults={
                "monthly_rate_kes": rate,
                "group_rep": rep,
                "notes": notes,
                "sort_order": order,
            },
        )
    for category, values in DEFAULT_LOOKUPS.items():
        for idx, val in enumerate(values, start=1):
            LookupOption.objects.get_or_create(
                category=category,
                value=val,
                defaults={
                    "is_active": True,
                    "is_system_default": val in PROTECTED_LOOKUP_VALUES,
                    "sort_order": idx,
                },
            )
    return settings_obj


def get_lookup_choices(category: str) -> list[tuple[str, str]]:
    qs = LookupOption.objects.filter(category=category, is_active=True).order_by("sort_order", "value")
    items = [(opt.value, opt.value) for opt in qs]
    if not items and category in DEFAULT_LOOKUPS:
        return [(v, v) for v in DEFAULT_LOOKUPS[category]]
    return items


class WelfareContribution(VoidableFinancialRecord):
    """Welfare Contributions Ledger (`04_Contributions_Ledger`)."""

    receipt_no = models.CharField(max_length=32, unique=True, blank=True, db_index=True)
    payment_date = models.DateField(default=timezone.localdate, db_index=True)
    member = models.ForeignKey(
        "core.Member",
        on_delete=models.PROTECT,
        related_name="welfare_contributions",
    )
    expected_monthly_rate_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
    )
    month_covered = models.CharField(
        max_length=7,
        db_index=True,
        help_text="Format: YYYY-MM (e.g., 2026-12)",
    )
    payment_method = models.CharField(max_length=40, default="M-PESA")
    transaction_ref = models.CharField(max_length=64, blank=True, db_index=True)
    base_amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    topup_amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        validators=[MinValueValidator(Decimal("0.00"))],
    )
    total_paid_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )
    recorded_by = models.CharField(max_length=150)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-payment_date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["transaction_ref"],
                condition=~Q(transaction_ref=""),
                name="uniq_nonempty_welfare_txn_ref",
            ),
            models.CheckConstraint(
                condition=Q(base_amount_kes__gte=0) & Q(topup_amount_kes__gte=0),
                name="chk_welfare_contrib_nonnegative",
            ),
        ]
        indexes = [
            models.Index(fields=["member", "payment_date"], name="idx_wcontrib_member_date"),
            models.Index(fields=["month_covered"], name="idx_wcontrib_month"),
        ]

    def __str__(self) -> str:
        return f"{self.receipt_no} — {self.member.full_name} (KES {self.total_paid_kes:,.2f})"

    @classmethod
    def generate_next_receipt_no(cls) -> str:
        prefix = "RCP-"
        existing = cls.objects.filter(receipt_no__startswith=prefix).values_list("receipt_no", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:04d}"

    def compute_payment_status(self, settings_obj: WelfareSettings | None = None) -> str:
        """Exact parity with `04_Contributions_Ledger` Payment_Status formula."""
        cfg = settings_obj or WelfareSettings.load()
        topup = self.topup_amount_kes or Decimal("0.00")
        base = self.base_amount_kes or Decimal("0.00")
        expected = self.member.monthly_rate if self.member_id else self.expected_monthly_rate_kes
        if not cfg.min_voluntary_topup_allowed and topup > Decimal("0.00"):
            return "TOP-UP BLOCKED"
        if topup > Decimal("0.00"):
            return "WITH TOP-UP"
        if base >= expected and expected > Decimal("0.00"):
            return "FULL"
        return "PARTIAL"

    @property
    def payment_status(self) -> str:
        return self.compute_payment_status()

    @property
    def is_missing_mpesa_ref(self) -> bool:
        return self.payment_method == "M-PESA" and not (self.transaction_ref or "").strip()

    @property
    def ref_check(self) -> str:
        if self.member_id and not self.member.is_welfare_member:
            return "INVALID MEMBER"
        if self.is_missing_mpesa_ref:
            return "MISSING REF"
        if self.transaction_ref:
            dup_exists = (
                WelfareContribution.objects.filter(transaction_ref=self.transaction_ref)
                .exclude(pk=self.pk)
                .exists()
            )
            if dup_exists:
                return "DUPLICATE REF"
        return "OK"

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()
        if self.month_covered:
            self.month_covered = self.month_covered.strip()
            if not MONTH_COVERED_RE.match(self.month_covered):
                errors["month_covered"] = "Enter Month Covered as YYYY-MM (for example, 2026-12)."

        if self.member_id and not self.member.is_welfare_member:
            errors["member"] = (
                f"{self.member.full_name} is registered as a General Church Congregant (not enrolled in Welfare). "
                "Enroll them in Welfare first or record their giving under Sunday Tithes."
            )

        base = self.base_amount_kes if self.base_amount_kes is not None else Decimal("0.00")
        topup = self.topup_amount_kes if self.topup_amount_kes is not None else Decimal("0.00")
        if base < Decimal("0.00"):
            errors["base_amount_kes"] = "Base amount cannot be negative."
        if topup < Decimal("0.00"):
            errors["topup_amount_kes"] = "Top-up amount cannot be negative."
        if base + topup <= Decimal("0.00"):
            errors["base_amount_kes"] = "Total contribution paid must be greater than KES 0.00."

        cfg = WelfareSettings.load()
        if not cfg.min_voluntary_topup_allowed and topup > Decimal("0.00"):
            errors["topup_amount_kes"] = (
                "Voluntary top-ups are currently disabled in Welfare Rules & Governance."
            )

        if self.transaction_ref:
            qs = WelfareContribution.objects.filter(transaction_ref__iexact=self.transaction_ref)
            if self.pk:
                qs = qs.exclude(pk=self.pk)
            if qs.exists():
                errors["transaction_ref"] = (
                    f"Duplicate transaction reference '{self.transaction_ref}'. Each non-empty reference must be unique."
                )

        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs) -> None:
        if not self.receipt_no or not self.receipt_no.strip():
            self.receipt_no = self.generate_next_receipt_no()
        else:
            self.receipt_no = self.receipt_no.strip().upper()
        if self.transaction_ref:
            self.transaction_ref = self.transaction_ref.strip().upper()
        if self.member_id:
            self.expected_monthly_rate_kes = self.member.monthly_rate
        self.base_amount_kes = self.base_amount_kes or Decimal("0.00")
        self.topup_amount_kes = self.topup_amount_kes or Decimal("0.00")
        self.total_paid_kes = self.base_amount_kes + self.topup_amount_kes
        super().save(*args, **kwargs)


class MMFTransaction(VoidableFinancialRecord):
    """Money Market Fund & Treasury Ledger (`05_MMF_Treasury`)."""

    class TxnType(models.TextChoices):
        DEPOSIT = "MMF Deposit", "MMF Deposit"
        INTEREST = "MMF Interest Earned", "MMF Interest Earned"
        WITHDRAWAL = "MMF Withdrawal", "MMF Withdrawal"
        CHARGE = "Bank/MMF Charge", "Bank/MMF Charge"

    POSITIVE_TYPES = {TxnType.DEPOSIT, TxnType.INTEREST}

    txn_date = models.DateField(default=timezone.localdate, db_index=True)
    txn_type = models.CharField(max_length=40, choices=TxnType.choices, db_index=True)
    reference = models.CharField(max_length=64)
    amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    signed_mmf_impact = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal("0.00"),
        editable=False,
    )
    approved_by = models.CharField(max_length=150)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["txn_date", "id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_kes__gt=0),
                name="chk_mmf_amount_positive",
            ),
        ]

    def __str__(self) -> str:
        return f"{self.txn_date} — {self.txn_type} ({self.reference}: KES {self.amount_kes:,.2f})"

    def clean(self) -> None:
        super().clean()
        if self.reference:
            self.reference = self.reference.strip().upper()
        if self.amount_kes is not None and self.amount_kes <= Decimal("0.00"):
            raise ValidationError({"amount_kes": "Amount must be strictly positive (greater than KES 0.00)."})

    def save(self, *args, **kwargs) -> None:
        if self.reference:
            self.reference = self.reference.strip().upper()
        amt = abs(self.amount_kes or Decimal("0.00"))
        self.amount_kes = amt
        self.signed_mmf_impact = amt if self.txn_type in self.POSITIVE_TYPES else -amt
        super().save(*args, **kwargs)


class WelfareDisbursement(VoidableFinancialRecord):
    """Events & Disbursements Ledger (`06_Events_Disbursements`)."""

    event_id = models.CharField(max_length=40, blank=True, db_index=True)
    disbursement_date = models.DateField(default=timezone.localdate, db_index=True)
    event_type = models.CharField(max_length=40, default="Bereavement")
    member = models.ForeignKey(
        "core.Member",
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name="welfare_disbursements",
    )
    non_member_name = models.CharField(
        max_length=150,
        blank=True,
        help_text="Populate only for Non-Member Compassion payouts when no registered member applies.",
    )
    beneficiary_name = models.CharField(max_length=200)
    beneficiary_type = models.CharField(max_length=50, default="Active Member")
    fund_source = models.CharField(max_length=50, default="Welfare Pool", db_index=True)
    expense_category = models.CharField(max_length=60, default="Direct Family Support", db_index=True)
    amount_kes = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        validators=[MinValueValidator(Decimal("0.01"))],
    )
    receipt_ref = models.CharField(max_length=64, blank=True)
    approved_by = models.CharField(max_length=150)
    notes = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-disbursement_date", "-id"]
        constraints = [
            models.CheckConstraint(
                condition=Q(amount_kes__gt=0),
                name="chk_welfare_disb_amount_positive",
            ),
        ]
        indexes = [
            models.Index(fields=["event_id", "fund_source"], name="idx_wdisb_event_fund"),
        ]

    def __str__(self) -> str:
        return f"{self.event_id} — {self.beneficiary_name} (KES {self.amount_kes:,.2f})"

    @property
    def display_member_name(self) -> str:
        if self.member_id and self.member:
            return self.member.full_name
        return self.non_member_name or "Non-Member"

    @property
    def display_member_id(self) -> str:
        if self.beneficiary_type == "Non-Member Compassion" or not self.member_id:
            return "NON-MEMBER"
        return self.member.member_id

    @classmethod
    def generate_next_event_id(cls, for_date: date | None = None) -> str:
        yr = (for_date or timezone.localdate()).year
        prefix = f"EVT-{yr}-"
        existing = cls.objects.filter(event_id__startswith=prefix).values_list("event_id", flat=True)
        max_num = 0
        for code in existing:
            suffix = code[len(prefix):]
            if suffix.isdigit():
                max_num = max(max_num, int(suffix))
        return f"{prefix}{max_num + 1:02d}"

    def clean(self) -> None:
        super().clean()
        errors: dict[str, str] = {}
        if self.event_id:
            self.event_id = self.event_id.strip().upper()
        if self.receipt_ref:
            self.receipt_ref = self.receipt_ref.strip().upper()
        if not self.member_id and not (self.non_member_name or "").strip():
            errors["non_member_name"] = (
                "Select an enrolled Member or enter a Non-Member Compassion name."
            )
        if self.amount_kes is not None and self.amount_kes <= Decimal("0.00"):
            errors["amount_kes"] = "Disbursement amount must be greater than KES 0.00."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs) -> None:
        if not self.event_id or not self.event_id.strip():
            self.event_id = self.generate_next_event_id(self.disbursement_date)
        else:
            self.event_id = self.event_id.strip().upper()
        if self.receipt_ref:
            self.receipt_ref = self.receipt_ref.strip().upper()
        super().save(*args, **kwargs)
