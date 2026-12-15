"""Django Admin registration for Pillar A Welfare models."""

from django.contrib import admin

from .models import (
    LookupOption,
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareSettings,
    WelfareTier,
)


@admin.register(WelfareTier)
class WelfareTierAdmin(admin.ModelAdmin):
    list_display = ("name", "monthly_rate_kes", "group_rep", "sort_order", "notes")


@admin.register(WelfareSettings)
class WelfareSettingsAdmin(admin.ModelAdmin):
    list_display = (
        "welfare_start_date",
        "probation_months",
        "max_arrears_months",
        "min_voluntary_topup_allowed",
        "default_bereavement_cap_kes",
        "default_wedding_cap_kes",
    )


@admin.register(LookupOption)
class LookupOptionAdmin(admin.ModelAdmin):
    list_display = ("category", "value", "is_active", "is_system_default", "sort_order")
    list_filter = ("category", "is_active")


@admin.register(WelfareContribution)
class WelfareContributionAdmin(admin.ModelAdmin):
    list_display = (
        "receipt_no",
        "payment_date",
        "member",
        "month_covered",
        "payment_method",
        "transaction_ref",
        "base_amount_kes",
        "topup_amount_kes",
        "total_paid_kes",
    )
    list_filter = ("payment_method", "month_covered")
    search_fields = ("receipt_no", "member__full_name", "member__member_id", "transaction_ref")


@admin.register(MMFTransaction)
class MMFTransactionAdmin(admin.ModelAdmin):
    list_display = ("txn_date", "txn_type", "reference", "amount_kes", "signed_mmf_impact", "approved_by")
    list_filter = ("txn_type",)
    search_fields = ("reference", "approved_by", "notes")


@admin.register(WelfareDisbursement)
class WelfareDisbursementAdmin(admin.ModelAdmin):
    list_display = (
        "event_id",
        "disbursement_date",
        "event_type",
        "beneficiary_name",
        "fund_source",
        "expense_category",
        "amount_kes",
    )
    list_filter = ("event_type", "fund_source", "expense_category")
    search_fields = ("event_id", "beneficiary_name", "receipt_ref")
