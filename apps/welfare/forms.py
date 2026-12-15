"""Forms for Pillar A: Church Welfare & MMF Treasury."""

from __future__ import annotations

from django import forms
from django.utils import timezone

from apps.core.models import Member
from apps.core.forms import MemberChoiceField

from .models import (
    LookupOption,
    MMFTransaction,
    WelfareContribution,
    WelfareDisbursement,
    WelfareSettings,
    WelfareTier,
    get_lookup_choices,
)

INPUT_CLS = (
    "w-full rounded border border-[#E5E7EB] bg-white px-3 py-2 text-sm text-slate-900 "
    "focus:border-[#7E1315] focus:outline-none focus:ring-1 focus:ring-[#7E1315]"
)
CHECKBOX_CLS = "h-4 w-4 rounded border-[#E5E7EB] text-[#7E1315] focus:ring-[#7E1315]"


class WelfareContributionForm(forms.ModelForm):
    save_and_add_another = forms.BooleanField(required=False, label="Save & add another")
    member = MemberChoiceField(queryset=Member.objects.none(), widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    receipt_no = forms.CharField(
        required=False,
        max_length=32,
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., RCP-0001)"}),
    )
    payment_method = forms.ChoiceField(choices=[], widget=forms.Select(attrs={"class": INPUT_CLS}))

    class Meta:
        model = WelfareContribution
        fields = [
            "receipt_no",
            "payment_date",
            "member",
            "month_covered",
            "payment_method",
            "transaction_ref",
            "base_amount_kes",
            "topup_amount_kes",
            "recorded_by",
            "notes",
        ]
        widgets = {
            "payment_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}),
            "month_covered": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "YYYY-MM (e.g., 2026-12)"}),
            "transaction_ref": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "M-PESA SMS code / Receipt ref"}),
            "base_amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "topup_amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "recorded_by": forms.TextInput(attrs={"class": INPUT_CLS}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Optional memo"}),
        }

    def __init__(self, *args, default_recorder: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = (
            Member.objects.filter(is_welfare_member=True).select_related("tier").order_by("full_name")
        )
        pm_choices = get_lookup_choices("payment_method")
        if self.instance and self.instance.pk and self.instance.payment_method:
            if self.instance.payment_method not in {c[0] for c in pm_choices}:
                pm_choices.append((self.instance.payment_method, self.instance.payment_method))
        self.fields["payment_method"].choices = pm_choices

        if not self.instance.pk:
            self.fields["month_covered"].initial = timezone.localdate().strftime("%Y-%m")
            if default_recorder:
                self.fields["recorded_by"].initial = default_recorder


class MMFTransactionForm(forms.ModelForm):
    class Meta:
        model = MMFTransaction
        fields = ["txn_date", "txn_type", "reference", "amount_kes", "approved_by", "notes"]
        widgets = {
            "txn_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "txn_type": forms.Select(attrs={"class": INPUT_CLS}),
            "reference": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "CIC-MMF-DEP-001"}),
            "amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0.01"}),
            "approved_by": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Committee Chair / Treasurer"}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Statement reference or purpose"}),
        }

    def __init__(self, *args, default_approver: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk and default_approver:
            self.fields["approved_by"].initial = default_approver


class WelfareDisbursementForm(forms.ModelForm):
    member = MemberChoiceField(queryset=Member.objects.none(), required=False, widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    event_id = forms.CharField(
        required=False,
        max_length=40,
        help_text="Use the same Event ID (e.g., EVT-2026-01) across multiple lines of one funeral or wedding for cumulative cap tracking.",
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated or existing EVT-YYYY-XX"}),
    )
    event_type = forms.ChoiceField(choices=[], widget=forms.Select(attrs={"class": INPUT_CLS}))
    beneficiary_type = forms.ChoiceField(choices=[], widget=forms.Select(attrs={"class": INPUT_CLS}))
    fund_source = forms.ChoiceField(choices=[], widget=forms.Select(attrs={"class": INPUT_CLS}))
    expense_category = forms.ChoiceField(choices=[], widget=forms.Select(attrs={"class": INPUT_CLS}))

    class Meta:
        model = WelfareDisbursement
        fields = [
            "event_id",
            "disbursement_date",
            "event_type",
            "member",
            "non_member_name",
            "beneficiary_name",
            "beneficiary_type",
            "fund_source",
            "expense_category",
            "amount_kes",
            "receipt_ref",
            "approved_by",
            "notes",
        ]
        widgets = {
            "disbursement_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}),
            "non_member_name": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Only if Non-Member Compassion"}),
            "beneficiary_name": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Family / Couple / Payee"}),
            "amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0.01"}),
            "receipt_ref": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "M-PESA / Cheque / Voucher ref"}),
            "approved_by": forms.TextInput(attrs={"class": INPUT_CLS}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Itemized payout description"}),
        }

    def __init__(self, *args, default_approver: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.filter(is_welfare_member=True).order_by("full_name")
        self.fields["member"].required = False
        for field_name, cat_key in (
            ("event_type", "event_type"),
            ("beneficiary_type", "beneficiary_type"),
            ("fund_source", "fund_source"),
            ("expense_category", "expense_category"),
        ):
            opts = get_lookup_choices(cat_key)
            cur = getattr(self.instance, field_name, "") if self.instance and self.instance.pk else ""
            if cur and cur not in {c[0] for c in opts}:
                opts.append((cur, cur))
            self.fields[field_name].choices = opts

        if not self.instance.pk and default_approver:
            self.fields["approved_by"].initial = default_approver


class WelfareReconciliationForm(forms.ModelForm):
    class Meta:
        model = WelfareSettings
        fields = ["actual_cash_on_hand_kes", "actual_mmf_balance_kes", "reconciliation_notes"]
        widgets = {
            "actual_cash_on_hand_kes": forms.NumberInput(
                attrs={"class": INPUT_CLS, "step": "0.01", "min": "0", "placeholder": "Actual M-PESA + Cash"}
            ),
            "actual_mmf_balance_kes": forms.NumberInput(
                attrs={"class": INPUT_CLS, "step": "0.01", "min": "0", "placeholder": "Actual MMF Statement"}
            ),
            "reconciliation_notes": forms.TextInput(
                attrs={"class": INPUT_CLS, "placeholder": "Statement date / reference"}
            ),
        }


class WelfareGovernanceSettingsForm(forms.ModelForm):
    class Meta:
        model = WelfareSettings
        fields = [
            "probation_months",
            "max_arrears_months",
            "min_voluntary_topup_allowed",
            "welfare_start_date",
            "default_bereavement_cap_kes",
            "default_wedding_cap_kes",
        ]
        widgets = {
            "probation_months": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0", "max": "24"}),
            "max_arrears_months": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0", "max": "24"}),
            "min_voluntary_topup_allowed": forms.CheckboxInput(attrs={"class": CHECKBOX_CLS}),
            "welfare_start_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "default_bereavement_cap_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "default_wedding_cap_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
        }


class WelfareTierForm(forms.ModelForm):
    class Meta:
        model = WelfareTier
        fields = ["monthly_rate_kes", "group_rep", "notes"]
        widgets = {
            "monthly_rate_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "group_rep": forms.TextInput(attrs={"class": INPUT_CLS}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS}),
        }


class LookupOptionCreateForm(forms.ModelForm):
    class Meta:
        model = LookupOption
        fields = ["category", "value"]
        widgets = {
            "category": forms.Select(attrs={"class": INPUT_CLS}),
            "value": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "New dropdown value"}),
        }

    def clean_value(self):
        return " ".join(self.cleaned_data["value"].strip().split())
