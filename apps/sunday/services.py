"""Ring-fenced accounting & statement services for Pillar B: Sunday Service & General Church Maintenance."""

from __future__ import annotations

from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.models import Member

from .models import (
    ChurchMaintenanceExpense,
    PaymentChannelChoices,
    SundayFundReconciliation,
    SundayServiceOffering,
    TitheRecord,
)

ZERO = Decimal("0.00")
PENNY = Decimal("0.01")
ONE_DEC = Decimal("0.1")


def _month_bounds(anchor: date, month_offset: int) -> tuple[date, date]:
    idx = anchor.year * 12 + (anchor.month - 1) + month_offset
    yr, mo = idx // 12, idx % 12 + 1
    first_day = date(yr, mo, 1)
    next_idx = idx + 1
    nyr, nmo = next_idx // 12, next_idx % 12 + 1
    last_day = date.fromordinal(date(nyr, nmo, 1).toordinal() - 1)
    return first_day, last_day


def compute_sunday_maintenance_dashboard(as_of_date: date | None = None) -> dict:
    """Compute ring-fenced Sunday & General Church Maintenance KPIs, category breakdown, and float reconciliation."""
    today = as_of_date or timezone.localdate()
    recon = SundayFundReconciliation.load()

    tithe_agg = TitheRecord.objects.filter(is_voided=False).aggregate(
        total=Coalesce(
            Sum("amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        cash=Coalesce(
            Sum("amount_kes", filter=Q(payment_method=PaymentChannelChoices.CASH)),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        digital=Coalesce(
            Sum(
                "amount_kes",
                filter=Q(
                    payment_method__in=[
                        PaymentChannelChoices.MPESA,
                        PaymentChannelChoices.BANK_TRANSFER,
                    ]
                ),
            ),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        count=Count("id"),
        distinct_tithers=Count("member", distinct=True),
    )
    total_tithes_kes = (tithe_agg["total"] or ZERO).quantize(PENNY)
    tithe_cash_kes = (tithe_agg["cash"] or ZERO).quantize(PENNY)
    tithe_digital_kes = (tithe_agg["digital"] or ZERO).quantize(PENNY)

    service_agg = SundayServiceOffering.objects.filter(is_voided=False).aggregate(
        offertory=Coalesce(
            Sum("offertory_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        love=Coalesce(
            Sum("love_offering_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        thanksgiving=Coalesce(
            Sum("thanksgiving_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        special=Coalesce(Sum("special_offering_kes"), Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2))),
        total=Coalesce(
            Sum("total_offering_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        cash=Coalesce(
            Sum("cash_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        digital=Coalesce(
            Sum("mpesa_bank_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        services_count=Count("id"),
    )
    total_offertory_kes = (service_agg["offertory"] or ZERO).quantize(PENNY)
    total_love_offering_kes = (service_agg["love"] or ZERO).quantize(PENNY)
    total_thanksgiving_kes = (service_agg["thanksgiving"] or ZERO).quantize(PENNY)
    total_special_offering_kes = (service_agg["special"] or ZERO).quantize(PENNY)
    total_bulk_offerings_kes = (service_agg["total"] or ZERO).quantize(PENNY)

    gross_sunday_income_kes = (
        total_tithes_kes
        + total_offertory_kes
        + total_love_offering_kes
        + total_thanksgiving_kes
        + total_special_offering_kes
    ).quantize(PENNY)

    expense_agg = ChurchMaintenanceExpense.objects.filter(is_voided=False).aggregate(
        total=Coalesce(
            Sum("amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        cash=Coalesce(
            Sum("amount_kes", filter=Q(payment_method=PaymentChannelChoices.CASH)),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        digital=Coalesce(
            Sum(
                "amount_kes",
                filter=Q(
                    payment_method__in=[
                        PaymentChannelChoices.MPESA,
                        PaymentChannelChoices.BANK_TRANSFER,
                    ]
                ),
            ),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        vouchers_count=Count("id"),
    )
    total_maintenance_spent_kes = (expense_agg["total"] or ZERO).quantize(PENNY)
    expense_cash_kes = (expense_agg["cash"] or ZERO).quantize(PENNY)
    expense_digital_kes = (expense_agg["digital"] or ZERO).quantize(PENNY)

    net_maintenance_balance_kes = (
        gross_sunday_income_kes - total_maintenance_spent_kes
    ).quantize(PENNY)

    # Channel-level expected ledger float for General Church Maintenance
    expected_cash_float_kes = (
        tithe_cash_kes + (service_agg["cash"] or ZERO) - expense_cash_kes
    ).quantize(PENNY)
    expected_mpesa_bank_float_kes = (
        tithe_digital_kes + (service_agg["digital"] or ZERO) - expense_digital_kes
    ).quantize(PENNY)

    cash_float_variance = (
        (recon.actual_cash_float_kes - expected_cash_float_kes).quantize(PENNY)
        if recon.actual_cash_float_kes is not None
        else None
    )
    mpesa_bank_float_variance = (
        (recon.actual_mpesa_bank_float_kes - expected_mpesa_bank_float_kes).quantize(PENNY)
        if recon.actual_mpesa_bank_float_kes is not None
        else None
    )
    has_float_variance = (
        (cash_float_variance is not None and abs(cash_float_variance) > PENNY)
        or (mpesa_bank_float_variance is not None and abs(mpesa_bank_float_variance) > PENNY)
    )

    # Spend by Category Breakdown (all 10 standard categories)
    raw_cat_totals = {
        row["category"]: (row["amt"] or ZERO).quantize(PENNY)
        for row in ChurchMaintenanceExpense.objects.filter(is_voided=False).values("category").annotate(
            amt=Coalesce(
                Sum("amount_kes"),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            )
        )
    }
    category_breakdown = []
    for cat_val, cat_label in ChurchMaintenanceExpense.Category.choices:
        spent = raw_cat_totals.get(cat_val, ZERO)
        share_pct = (
            ((spent / total_maintenance_spent_kes) * Decimal("100.0")).quantize(
                ONE_DEC, rounding=ROUND_HALF_UP
            )
            if total_maintenance_spent_kes > ZERO
            else Decimal("0.0")
        )
        category_breakdown.append(
            {
                "category": cat_label,
                "amount_kes": spent,
                "share_pct": share_pct,
            }
        )

    # Monthly Sunday Income vs Maintenance Expenditure (Rolling 6 Months)
    monthly_summary = []
    tot_m_tithes = ZERO
    tot_m_offerings = ZERO
    tot_m_gross = ZERO
    tot_m_spent = ZERO
    tot_m_net = ZERO
    for offset in range(-5, 1):
        m_start, m_end = _month_bounds(today, offset)
        m_tithes = (
            TitheRecord.objects.filter(is_voided=False, service_date__gte=m_start, service_date__lte=m_end).aggregate(
                s=Coalesce(
                    Sum("amount_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        m_offerings = (
            SundayServiceOffering.objects.filter(
                is_voided=False,
                service_date__gte=m_start, service_date__lte=m_end
            ).aggregate(
                s=Coalesce(
                    Sum("total_offering_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        m_gross = (m_tithes + m_offerings).quantize(PENNY)
        m_spent = (
            ChurchMaintenanceExpense.objects.filter(
                is_voided=False,
                expense_date__gte=m_start, expense_date__lte=m_end
            ).aggregate(
                s=Coalesce(
                    Sum("amount_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        m_net = (m_gross - m_spent).quantize(PENNY)
        tot_m_tithes += m_tithes
        tot_m_offerings += m_offerings
        tot_m_gross += m_gross
        tot_m_spent += m_spent
        tot_m_net += m_net
        monthly_summary.append(
            {
                "month_label": m_start.strftime("%b %Y"),
                "tithes_kes": m_tithes,
                "offerings_kes": m_offerings,
                "gross_income_kes": m_gross,
                "maintenance_spent_kes": m_spent,
                "net_surplus_kes": m_net,
            }
        )

    monthly_max = max((max(row["gross_income_kes"], row["maintenance_spent_kes"]) for row in monthly_summary), default=ZERO)
    for row in monthly_summary:
        row["income_bar_pct"] = min(100, int(row["gross_income_kes"] * 100 / monthly_max)) if monthly_max else 0
        row["spend_bar_pct"] = min(100, int(row["maintenance_spent_kes"] * 100 / monthly_max)) if monthly_max else 0

    recent_services = list(SundayServiceOffering.objects.filter(is_voided=False).order_by("-service_date", "-id")[:12])
    recent_expenses = list(ChurchMaintenanceExpense.objects.filter(is_voided=False).order_by("-expense_date", "-id")[:10])

    return {
        "as_of_date": today,
        "reconciliation": recon,
        "total_tithes_kes": total_tithes_kes,
        "tithes_count": tithe_agg["count"] or 0,
        "distinct_tithers": tithe_agg["distinct_tithers"] or 0,
        "total_offertory_kes": total_offertory_kes,
        "total_love_offering_kes": total_love_offering_kes,
        "total_thanksgiving_kes": total_thanksgiving_kes,
        "total_special_offering_kes": total_special_offering_kes,
        "total_bulk_offerings_kes": total_bulk_offerings_kes,
        "services_count": service_agg["services_count"] or 0,
        "gross_sunday_income_kes": gross_sunday_income_kes,
        "total_maintenance_spent_kes": total_maintenance_spent_kes,
        "vouchers_count": expense_agg["vouchers_count"] or 0,
        "net_maintenance_balance_kes": net_maintenance_balance_kes,
        "expected_cash_float_kes": expected_cash_float_kes,
        "expected_mpesa_bank_float_kes": expected_mpesa_bank_float_kes,
        "cash_float_variance": cash_float_variance,
        "mpesa_bank_float_variance": mpesa_bank_float_variance,
        "has_float_variance": has_float_variance,
        "category_breakdown": category_breakdown,
        "monthly_summary": monthly_summary,
        "monthly_totals": {
            "tithes_kes": tot_m_tithes.quantize(PENNY),
            "offerings_kes": tot_m_offerings.quantize(PENNY),
            "gross_income_kes": tot_m_gross.quantize(PENNY),
            "maintenance_spent_kes": tot_m_spent.quantize(PENNY),
            "net_surplus_kes": tot_m_net.quantize(PENNY),
        },
        "recent_services": recent_services,
        "recent_expenses": recent_expenses,
    }


def compute_member_tithe_statement(
    member: Member,
    *,
    year: int | None = None,
    date_from: date | None = None,
    date_to: date | None = None,
) -> dict:
    """Compute a per-person Tithe Statement filtered by year or date range."""
    qs = TitheRecord.objects.filter(member=member, is_voided=False).order_by("-service_date", "-id")
    if year and not (date_from or date_to):
        qs = qs.filter(service_date__year=year)
    if date_from:
        qs = qs.filter(service_date__gte=date_from)
    if date_to:
        qs = qs.filter(service_date__lte=date_to)

    records = list(qs)
    agg = qs.aggregate(
        total=Coalesce(
            Sum("amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        mpesa=Coalesce(
            Sum("amount_kes", filter=Q(payment_method=PaymentChannelChoices.MPESA)),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        cash=Coalesce(
            Sum("amount_kes", filter=Q(payment_method=PaymentChannelChoices.CASH)),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        bank=Coalesce(
            Sum("amount_kes", filter=Q(payment_method=PaymentChannelChoices.BANK_TRANSFER)),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        count=Count("id"),
    )

    if date_from or date_to:
        period_label = f"{date_from.isoformat() if date_from else 'Inception'} to {date_to.isoformat() if date_to else timezone.localdate().isoformat()}"
    elif year:
        period_label = f"Calendar Year {year}"
    else:
        period_label = "All Recorded Tithes"

    return {
        "member": member,
        "period_label": period_label,
        "year": year,
        "date_from": date_from,
        "date_to": date_to,
        "records": records,
        "total_tithes_kes": (agg["total"] or ZERO).quantize(PENNY),
        "mpesa_total_kes": (agg["mpesa"] or ZERO).quantize(PENNY),
        "cash_total_kes": (agg["cash"] or ZERO).quantize(PENNY),
        "bank_total_kes": (agg["bank"] or ZERO).quantize(PENNY),
        "receipts_count": agg["count"] or 0,
        "generated_on": timezone.localdate(),
    }
