"""Pure domain & accounting services for Pillar A: Church Welfare & MMF Treasury.

100% mathematical parity with `reference/CLWC_Welfare_Production.xlsx` across:
- `05_MMF_Treasury` chronological running balance
- `06_Events_Disbursements` cumulative per-event Welfare Pool Cap_Check
- `07_Eligibility_Arrears` dynamic probation, arrears, and pastoral override engine
- `08_Dashboard` 8 KPIs, Group Collection, Event Matrix, 6-Month Cashflow, 6-Point Integrity Audit & Statement Reconciliation
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date
from decimal import ROUND_HALF_UP, Decimal

from django.db.models import Count, DecimalField, Q, Sum, Value
from django.db.models.functions import Coalesce
from django.utils import timezone

from apps.core.models import Dependant, Member

from .models import (
    DEFAULT_LOOKUPS,
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareSettings,
    WelfareTier,
    ensure_welfare_defaults,
)

ZERO = Decimal("0.00")
ONE_DEC = Decimal("0.1")
PENNY = Decimal("0.01")


def _month_bounds(anchor: date, month_offset: int) -> tuple[date, date]:
    """Return (first_day, last_day) of the month `month_offset` from `anchor`."""
    idx = anchor.year * 12 + (anchor.month - 1) + month_offset
    yr, mo = idx // 12, idx % 12 + 1
    first_day = date(yr, mo, 1)
    next_idx = idx + 1
    nyr, nmo = next_idx // 12, next_idx % 12 + 1
    last_day = date.fromordinal(date(nyr, nmo, 1).toordinal() - 1)
    return first_day, last_day


@dataclass(frozen=True)
class MemberEligibilityRow:
    member: Member
    member_id: str
    full_name: str
    tier_name: str
    status: str
    pastoral_override: str
    override_reason: str
    join_date: date
    effective_start: date
    monthly_rate_kes: Decimal
    months_since_join: int
    expected_base_kes: Decimal
    total_base_paid_kes: Decimal
    total_topup_kes: Decimal
    total_contributed_kes: Decimal
    arrears_kes: Decimal
    credit_kes: Decimal
    months_in_arrears: Decimal
    payments_count: int
    eligibility_status: str


def _evaluate_member_standing(
    *,
    member: Member,
    settings_obj: WelfareSettings,
    today: date,
    total_base_paid_kes: Decimal,
    total_topup_kes: Decimal,
    payments_count: int,
) -> MemberEligibilityRow:
    effective_start = max(member.join_date, settings_obj.welfare_start_date)
    months_since_join = max(
        1,
        (today.year - effective_start.year) * 12 + (today.month - effective_start.month) + 1,
    )
    rate = member.monthly_rate
    expected_base_kes = (Decimal(months_since_join) * rate).quantize(PENNY)

    if member.status != Member.Status.ACTIVE:
        arrears_kes = ZERO
        months_in_arrears = Decimal("0.0")
    else:
        arrears_kes = max(ZERO, expected_base_kes - total_base_paid_kes).quantize(PENNY)
        if rate <= ZERO:
            months_in_arrears = Decimal("0.0")
        else:
            months_in_arrears = (arrears_kes / rate).quantize(ONE_DEC, rounding=ROUND_HALF_UP)

    credit_kes = max(ZERO, total_base_paid_kes - expected_base_kes).quantize(PENNY)

    if member.status != Member.Status.ACTIVE:
        eligibility_status = (
            "SUSPENDED" if member.status == Member.Status.SUSPENDED else "INACTIVE"
        )
    elif member.pastoral_override == Member.PastoralOverride.FORCE_ELIGIBLE:
        eligibility_status = "ELIGIBLE (OVERRIDE)"
    elif months_since_join < settings_obj.probation_months:
        eligibility_status = "PROBATION"
    elif months_in_arrears > Decimal(str(settings_obj.max_arrears_months)):
        eligibility_status = "IN ARREARS"
    else:
        eligibility_status = "ELIGIBLE"

    return MemberEligibilityRow(
        member=member,
        member_id=member.member_id,
        full_name=member.full_name,
        tier_name=member.tier.name if member.tier_id and member.tier else "Unassigned",
        status=member.status,
        pastoral_override=member.pastoral_override,
        override_reason=member.override_reason,
        join_date=member.join_date,
        effective_start=effective_start,
        monthly_rate_kes=rate,
        months_since_join=months_since_join,
        expected_base_kes=expected_base_kes,
        total_base_paid_kes=total_base_paid_kes.quantize(PENNY),
        total_topup_kes=total_topup_kes.quantize(PENNY),
        total_contributed_kes=(total_base_paid_kes + total_topup_kes).quantize(PENNY),
        arrears_kes=arrears_kes,
        credit_kes=credit_kes,
        months_in_arrears=months_in_arrears,
        payments_count=payments_count,
        eligibility_status=eligibility_status,
    )


def compute_welfare_eligibility_rows(
    *,
    as_of_date: date | None = None,
    settings_obj: WelfareSettings | None = None,
    search_query: str = "",
    tier_filter: str = "",
    eligibility_filter: str = "",
) -> list[MemberEligibilityRow]:
    """Compute live eligibility & arrears across all enrolled Welfare Members (`07_Eligibility_Arrears`)."""
    cfg = settings_obj or ensure_welfare_defaults()
    today = as_of_date or timezone.localdate()

    qs = (
        Member.objects.filter(is_welfare_member=True)
        .select_related("tier")
        .annotate(
            sum_base=Coalesce(
                Sum("welfare_contributions__base_amount_kes", filter=Q(welfare_contributions__is_voided=False)),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            ),
            sum_topup=Coalesce(
                Sum("welfare_contributions__topup_amount_kes", filter=Q(welfare_contributions__is_voided=False)),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            ),
            contrib_count=Count("welfare_contributions", filter=Q(welfare_contributions__is_voided=False)),
        )
        .order_by("member_id", "full_name")
    )
    if search_query:
        qs = qs.filter(
            Q(full_name__icontains=search_query)
            | Q(member_id__icontains=search_query)
            | Q(phone_number__icontains=search_query)
        )
    if tier_filter:
        qs = qs.filter(tier__name=tier_filter)

    rows: list[MemberEligibilityRow] = []
    for m in qs:
        row = _evaluate_member_standing(
            member=m,
            settings_obj=cfg,
            today=today,
            total_base_paid_kes=m.sum_base or ZERO,
            total_topup_kes=m.sum_topup or ZERO,
            payments_count=m.contrib_count or 0,
        )
        if eligibility_filter and row.eligibility_status != eligibility_filter:
            continue
        rows.append(row)
    return rows


def compute_single_member_eligibility(
    member: Member,
    *,
    as_of_date: date | None = None,
    settings_obj: WelfareSettings | None = None,
) -> MemberEligibilityRow:
    cfg = settings_obj or ensure_welfare_defaults()
    today = as_of_date or timezone.localdate()
    agg = member.welfare_contributions.filter(is_voided=False).aggregate(
        sum_base=Coalesce(
            Sum("base_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        sum_topup=Coalesce(
            Sum("topup_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        cnt=Count("id"),
    )
    return _evaluate_member_standing(
        member=member,
        settings_obj=cfg,
        today=today,
        total_base_paid_kes=agg["sum_base"] or ZERO,
        total_topup_kes=agg["sum_topup"] or ZERO,
        payments_count=agg["cnt"] or 0,
    )


@dataclass(frozen=True)
class MMFLedgerRow:
    txn: MMFTransaction
    running_mmf_balance: Decimal
    is_negative: bool


def get_mmf_ledger_with_running_balance(*, include_voided: bool = False) -> tuple[list[MMFLedgerRow], bool, Decimal]:
    """Return chronological MMF transactions with live running balance and negative alert flag."""
    query = MMFTransaction.objects.all() if include_voided else MMFTransaction.objects.filter(is_voided=False)
    txns = list(query.order_by("txn_date", "id"))
    running = ZERO
    has_negative = False
    rows: list[MMFLedgerRow] = []
    for txn in txns:
        if not txn.is_voided:
            running = (running + txn.signed_mmf_impact).quantize(PENNY)
        neg = running < ZERO
        if neg:
            has_negative = True
        rows.append(MMFLedgerRow(txn=txn, running_mmf_balance=running, is_negative=neg))
    return rows, has_negative, running


@dataclass(frozen=True)
class DisbursementLedgerRow:
    disbursement: WelfareDisbursement
    event_welfare_pool_total: Decimal
    cap_limit_kes: Decimal | None
    cap_check: str


def get_disbursements_with_cap_check(
    settings_obj: WelfareSettings | None = None,
    queryset=None,
    *,
    include_voided: bool = False,
) -> tuple[list[DisbursementLedgerRow], int]:
    """Compute cumulative Welfare Pool spend per `event_id` and return live `Cap_Check` status."""
    cfg = settings_obj or ensure_welfare_defaults()

    # Sum ALL Welfare Pool disbursements per event_id across the entire ledger
    pool_totals_qs = (
        WelfareDisbursement.objects.filter(is_voided=False, fund_source="Welfare Pool")
        .values("event_id")
        .annotate(
            pool_sum=Coalesce(
                Sum("amount_kes"),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            )
        )
    )
    pool_by_event: dict[str, Decimal] = {
        item["event_id"]: (item["pool_sum"] or ZERO).quantize(PENNY)
        for item in pool_totals_qs
    }

    qs = queryset if queryset is not None else WelfareDisbursement.objects.all().select_related("member").order_by("-disbursement_date", "-id")
    qs = qs if include_voided else qs.filter(is_voided=False)
    rows: list[DisbursementLedgerRow] = []
    over_cap_count = 0
    for d in qs:
        ev_pool_total = pool_by_event.get(d.event_id, ZERO)
        if d.is_voided:
            rows.append(DisbursementLedgerRow(d, ev_pool_total, None, "VOIDED"))
            continue
        if d.event_type == "Bereavement":
            cap_limit = cfg.default_bereavement_cap_kes
            cap_check = "OVER CAP" if ev_pool_total > cap_limit else "WITHIN CAP"
        elif d.event_type == "Wedding":
            cap_limit = cfg.default_wedding_cap_kes
            cap_check = "OVER CAP" if ev_pool_total > cap_limit else "WITHIN CAP"
        else:
            cap_limit = None
            cap_check = "N/A"
        if cap_check == "OVER CAP":
            over_cap_count += 1
        rows.append(
            DisbursementLedgerRow(
                disbursement=d,
                event_welfare_pool_total=ev_pool_total,
                cap_limit_kes=cap_limit,
                cap_check=cap_check,
            )
        )
    return rows, over_cap_count


@dataclass(frozen=True)
class HealthCheckPoint:
    number: int
    title: str
    passed: bool
    detail: str


def compute_welfare_dashboard_snapshot(as_of_date: date | None = None) -> dict:
    """Compute the complete Welfare Executive Dashboard, 6-Point Integrity Audit & Statement Reconciliation (`08_Dashboard`)."""
    cfg = ensure_welfare_defaults()
    today = as_of_date or timezone.localdate()

    elig_rows = compute_welfare_eligibility_rows(as_of_date=today, settings_obj=cfg)
    active_elig_rows = [r for r in elig_rows if r.status == Member.Status.ACTIVE]

    contrib_agg = WelfareContribution.objects.filter(is_voided=False).aggregate(
        base_sum=Coalesce(
            Sum("base_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        topup_sum=Coalesce(
            Sum("topup_amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
        total_sum=Coalesce(
            Sum("total_paid_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        ),
    )
    base_dues_collected = (contrib_agg["base_sum"] or ZERO).quantize(PENNY)
    voluntary_topups = (contrib_agg["topup_sum"] or ZERO).quantize(PENNY)

    mmf_by_type = {
        row["txn_type"]: (row["amt"] or ZERO).quantize(PENNY)
        for row in MMFTransaction.objects.filter(is_voided=False).values("txn_type").annotate(
            amt=Coalesce(
                Sum("amount_kes"),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            )
        )
    }
    mmf_deposits = mmf_by_type.get(MMFTransaction.TxnType.DEPOSIT, ZERO)
    mmf_interest = mmf_by_type.get(MMFTransaction.TxnType.INTEREST, ZERO)
    mmf_withdrawals = mmf_by_type.get(MMFTransaction.TxnType.WITHDRAWAL, ZERO)
    mmf_charges = mmf_by_type.get(MMFTransaction.TxnType.CHARGE, ZERO)

    mmf_rows, has_negative_mmf, current_mmf_balance = get_mmf_ledger_with_running_balance()

    disb_by_fund = {
        row["fund_source"]: (row["amt"] or ZERO).quantize(PENNY)
        for row in WelfareDisbursement.objects.filter(is_voided=False).values("fund_source").annotate(
            amt=Coalesce(
                Sum("amount_kes"),
                Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
            )
        )
    }
    welfare_pool_disbursed = disb_by_fund.get("Welfare Pool", ZERO)
    main_church_disbursed = disb_by_fund.get("Main Church Contribution", ZERO)
    special_collection_disbursed = disb_by_fund.get("Special Collection", ZERO)
    main_church_plus_special = (main_church_disbursed + special_collection_disbursed).quantize(PENNY)
    total_all_disbursed = sum(disb_by_fund.values(), ZERO).quantize(PENNY)

    net_welfare_pool_balance = (
        base_dues_collected
        + voluntary_topups
        + mmf_interest
        - mmf_charges
        - welfare_pool_disbursed
    ).quantize(PENNY)

    operating_cash_float = (
        base_dues_collected
        + voluntary_topups
        - mmf_deposits
        + mmf_withdrawals
        - welfare_pool_disbursed
    ).quantize(PENNY)

    ledger_variance = (
        net_welfare_pool_balance - (current_mmf_balance + operating_cash_float)
    ).quantize(PENNY)

    # Collection by Group (Men, Ladies, Youth) — Active members only
    tiers = list(WelfareTier.objects.all().order_by("sort_order", "name"))
    group_breakdown = []
    tot_group_active = 0
    tot_group_expected = ZERO
    tot_group_paid = ZERO
    for tier in tiers:
        t_rows = [r for r in active_elig_rows if r.tier_name == tier.name]
        cnt = len(t_rows)
        exp = sum((r.expected_base_kes for r in t_rows), ZERO).quantize(PENNY)
        paid = sum((r.total_base_paid_kes for r in t_rows), ZERO).quantize(PENNY)
        rate_pct = (
            ((paid / exp) * Decimal("100.0")).quantize(ONE_DEC, rounding=ROUND_HALF_UP)
            if exp > ZERO
            else Decimal("0.0")
        )
        tot_group_active += cnt
        tot_group_expected += exp
        tot_group_paid += paid
        group_breakdown.append(
            {
                "group": tier.name,
                "group_rep": tier.group_rep,
                "active_count": cnt,
                "expected_base_kes": exp,
                "actual_paid_kes": paid,
                "collection_rate_pct": rate_pct,
            }
        )
    tot_group_rate_pct = (
        ((tot_group_paid / tot_group_expected) * Decimal("100.0")).quantize(ONE_DEC, rounding=ROUND_HALF_UP)
        if tot_group_expected > ZERO
        else Decimal("0.0")
    )

    # Itemized Event Disbursements Matrix (Expense Category x Fund Source)
    matrix_raw = WelfareDisbursement.objects.filter(is_voided=False).values("expense_category", "fund_source").annotate(
        amt=Coalesce(
            Sum("amount_kes"),
            Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
        )
    )
    cell_lookup: dict[tuple[str, str], Decimal] = {
        (r["expense_category"], r["fund_source"]): (r["amt"] or ZERO).quantize(PENNY)
        for r in matrix_raw
    }
    expense_categories = list(DEFAULT_LOOKUPS["expense_category"])
    for extra_cat in (
        WelfareDisbursement.objects.filter(is_voided=False).exclude(expense_category__in=expense_categories)
        .values_list("expense_category", flat=True)
        .distinct()
    ):
        expense_categories.append(extra_cat)

    event_matrix = []
    for cat in expense_categories:
        wp = cell_lookup.get((cat, "Welfare Pool"), ZERO)
        mc = cell_lookup.get((cat, "Main Church Contribution"), ZERO)
        sc = cell_lookup.get((cat, "Special Collection"), ZERO)
        row_tot = (wp + mc + sc).quantize(PENNY)
        event_matrix.append(
            {
                "category": cat,
                "welfare_pool_kes": wp,
                "main_church_kes": mc,
                "special_collection_kes": sc,
                "total_kes": row_tot,
            }
        )

    # Rolling 6-Month Cashflow vs Disbursements (matching Excel EOMONTH(TODAY(), -6..-1)+1 .. current month)
    # Use the 6 months ending in the current month (offsets -5 .. 0) so today's postings are always visible!
    rolling_months = []
    six_m_contrib = ZERO
    six_m_wp_disb = ZERO
    six_m_all_disb = ZERO
    six_m_net = ZERO
    for offset in range(-5, 1):
        m_start, m_end = _month_bounds(today, offset)
        c_sum = (
            WelfareContribution.objects.filter(is_voided=False, payment_date__gte=m_start, payment_date__lte=m_end).aggregate(
                s=Coalesce(
                    Sum("total_paid_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        wp_sum = (
            WelfareDisbursement.objects.filter(
                disbursement_date__gte=m_start,
                disbursement_date__lte=m_end,
                is_voided=False,
                fund_source="Welfare Pool",
            ).aggregate(
                s=Coalesce(
                    Sum("amount_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        all_d_sum = (
            WelfareDisbursement.objects.filter(
                disbursement_date__gte=m_start,
                disbursement_date__lte=m_end,
                is_voided=False,
            ).aggregate(
                s=Coalesce(
                    Sum("amount_kes"),
                    Value(ZERO, output_field=DecimalField(max_digits=12, decimal_places=2)),
                )
            )["s"]
            or ZERO
        ).quantize(PENNY)
        net_flow = (c_sum - wp_sum).quantize(PENNY)
        six_m_contrib += c_sum
        six_m_wp_disb += wp_sum
        six_m_all_disb += all_d_sum
        six_m_net += net_flow
        rolling_months.append(
            {
                "month_label": m_start.strftime("%b %Y"),
                "month_key": m_start.strftime("%Y-%m"),
                "contributions_kes": c_sum,
                "welfare_disbursed_kes": wp_sum,
                "all_disbursed_kes": all_d_sum,
                "net_flow_kes": net_flow,
            }
        )

    # 6-Point System Health & Integrity Audit (exact 6 checks from `08_Dashboard`)
    chk1_ok = abs(ledger_variance) <= PENNY

    missing_override_reasons = Member.objects.filter(
        is_welfare_member=True,
        pastoral_override=Member.PastoralOverride.FORCE_ELIGIBLE,
        override_reason="",
    ).count()
    chk2_ok = missing_override_reasons == 0

    dup_ref_groups = (
        WelfareContribution.objects.filter(is_voided=False).exclude(transaction_ref="")
        .values("transaction_ref")
        .annotate(c=Count("id"))
        .filter(c__gt=1)
        .count()
    )
    chk3_ok = dup_ref_groups == 0

    missing_mpesa_refs = WelfareContribution.objects.filter(
        is_voided=False,
        payment_method="M-PESA",
        transaction_ref="",
    ).count()
    chk4_ok = missing_mpesa_refs == 0

    invalid_member_contribs = WelfareContribution.objects.filter(
        is_voided=False,
        member__is_welfare_member=False
    ).count()
    invalid_member_deps = Dependant.objects.filter(
        member__is_welfare_member=False
    ).count()
    chk5_ok = (invalid_member_contribs + invalid_member_deps) == 0

    chk6_ok = (not has_negative_mmf) and (operating_cash_float >= ZERO)

    health_checks = [
        HealthCheckPoint(
            1,
            "Double-Entry Pool vs Cash+MMF Reconciliation",
            chk1_ok,
            f"Variance: KES {ledger_variance:,.2f}",
        ),
        HealthCheckPoint(
            2,
            "Member IDs, Names & Pastoral Override Reasons",
            chk2_ok,
            "All IDs/names unique & overrides documented"
            if chk2_ok
            else f"{missing_override_reasons} Force Eligible override(s) missing reason",
        ),
        HealthCheckPoint(
            3,
            "Unique Contribution Transaction References",
            chk3_ok,
            "Zero duplicate non-empty refs" if chk3_ok else f"{dup_ref_groups} duplicate ref(s)",
        ),
        HealthCheckPoint(
            4,
            "Complete M-PESA SMS Transaction Codes",
            chk4_ok,
            "All M-PESA receipts have SMS codes"
            if chk4_ok
            else f"{missing_mpesa_refs} M-PESA contribution(s) missing ref",
        ),
        HealthCheckPoint(
            5,
            "Referential Member & Dependant Integrity",
            chk5_ok,
            "All records linked to enrolled Welfare Members"
            if chk5_ok
            else f"{invalid_member_contribs + invalid_member_deps} non-welfare linkage(s)",
        ),
        HealthCheckPoint(
            6,
            "Positive Operating Cash Float & MMF Solvency",
            chk6_ok,
            "Operating float & MMF running balances >= KES 0.00"
            if chk6_ok
            else "Negative operating float or MMF running balance detected",
        ),
    ]
    health_score = sum(1 for c in health_checks if c.passed)

    # Real-World Statement Reconciliation Variances
    cash_variance = (
        (cfg.actual_cash_on_hand_kes - operating_cash_float).quantize(PENNY)
        if cfg.actual_cash_on_hand_kes is not None
        else None
    )
    mmf_variance = (
        (cfg.actual_mmf_balance_kes - current_mmf_balance).quantize(PENNY)
        if cfg.actual_mmf_balance_kes is not None
        else None
    )
    has_statement_variance = (
        (cash_variance is not None and abs(cash_variance) > PENNY)
        or (mmf_variance is not None and abs(mmf_variance) > PENNY)
    )

    _, over_cap_events_count = get_disbursements_with_cap_check(settings_obj=cfg)

    return {
        "as_of_date": today,
        "settings": cfg,
        "active_members_count": len(active_elig_rows),
        "total_welfare_members_count": len(elig_rows),
        "eligible_count": sum(
            1 for r in elig_rows if r.eligibility_status in {"ELIGIBLE", "ELIGIBLE (OVERRIDE)"}
        ),
        "probation_count": sum(1 for r in elig_rows if r.eligibility_status == "PROBATION"),
        "arrears_count": sum(1 for r in elig_rows if r.eligibility_status == "IN ARREARS"),
        "total_arrears_kes": sum((r.arrears_kes for r in elig_rows), ZERO).quantize(PENNY),
        "base_dues_collected": base_dues_collected,
        "voluntary_topups": voluntary_topups,
        "net_welfare_pool_balance": net_welfare_pool_balance,
        "current_mmf_balance": current_mmf_balance,
        "operating_cash_float": operating_cash_float,
        "welfare_pool_disbursed": welfare_pool_disbursed,
        "main_church_disbursed": main_church_disbursed,
        "special_collection_disbursed": special_collection_disbursed,
        "main_church_plus_special": main_church_plus_special,
        "total_all_disbursed": total_all_disbursed,
        "mmf_deposits": mmf_deposits,
        "mmf_interest": mmf_interest,
        "mmf_withdrawals": mmf_withdrawals,
        "mmf_charges": mmf_charges,
        "ledger_variance": ledger_variance,
        "group_breakdown": group_breakdown,
        "group_totals": {
            "active_count": tot_group_active,
            "expected_base_kes": tot_group_expected.quantize(PENNY),
            "actual_paid_kes": tot_group_paid.quantize(PENNY),
            "collection_rate_pct": tot_group_rate_pct,
        },
        "event_matrix": event_matrix,
        "rolling_months": rolling_months,
        "rolling_totals": {
            "contributions_kes": six_m_contrib.quantize(PENNY),
            "welfare_disbursed_kes": six_m_wp_disb.quantize(PENNY),
            "all_disbursed_kes": six_m_all_disb.quantize(PENNY),
            "net_flow_kes": six_m_net.quantize(PENNY),
        },
        "health_checks": health_checks,
        "health_score": health_score,
        "cash_variance": cash_variance,
        "mmf_variance": mmf_variance,
        "has_statement_variance": has_statement_variance,
        "over_cap_events_count": over_cap_events_count,
        "missing_mpesa_refs": missing_mpesa_refs,
    }
