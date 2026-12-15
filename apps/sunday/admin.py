"""Django Admin registration for Pillar B Sunday & Maintenance models."""

from django.contrib import admin

from .models import (
    ChurchMaintenanceExpense,
    SundayFundReconciliation,
    SundayServiceOffering,
    TitheRecord,
)


@admin.register(TitheRecord)
class TitheRecordAdmin(admin.ModelAdmin):
    list_display = ("receipt_no", "service_date", "member", "payment_method", "transaction_ref", "amount_kes", "recorded_by")
    list_filter = ("payment_method", "service_date")
    search_fields = ("receipt_no", "member__full_name", "member__member_id", "transaction_ref")


@admin.register(SundayServiceOffering)
class SundayServiceOfferingAdmin(admin.ModelAdmin):
    list_display = (
        "service_code",
        "service_date",
        "service_type",
        "attendance_count",
        "offertory_kes",
        "love_offering_kes",
        "thanksgiving_kes",
        "total_offering_kes",
    )
    list_filter = ("service_type", "service_date")
    search_fields = ("service_code", "counted_by_primary", "counted_by_secondary")


@admin.register(ChurchMaintenanceExpense)
class ChurchMaintenanceExpenseAdmin(admin.ModelAdmin):
    list_display = ("voucher_no", "expense_date", "category", "payee_vendor", "payment_method", "amount_kes", "approved_by")
    list_filter = ("category", "payment_method")
    search_fields = ("voucher_no", "payee_vendor", "description", "transaction_ref")


@admin.register(SundayFundReconciliation)
class SundayFundReconciliationAdmin(admin.ModelAdmin):
    list_display = ("actual_cash_float_kes", "actual_mpesa_bank_float_kes", "reconciled_by", "reconciled_at")
