"""Forms for Pillar B: Sunday Service Contributions & General Church Maintenance."""

from __future__ import annotations

from django import forms

from apps.core.models import Member
from apps.core.forms import MemberChoiceField

from .models import (
    ChurchProject,
    ChurchMaintenanceExpense,
    ProjectContribution,
    ProjectPledge,
    SundayFundReconciliation,
    SundayServiceOffering,
    TitheRecord,
    most_recent_sunday,
)

INPUT_CLS = (
    "w-full rounded border border-[#E5E7EB] bg-white px-3 py-2 text-sm text-slate-900 "
    "focus:border-[#0F6A52] focus:outline-none focus:ring-1 focus:ring-[#0F6A52]"
)


class TitheRecordForm(forms.ModelForm):
    save_and_add_another = forms.BooleanField(required=False, label="Save & add another")
    member = MemberChoiceField(queryset=Member.objects.none(), required=False, widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    receipt_no = forms.CharField(
        required=False,
        max_length=32,
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., TTH-20261213-001)"}),
    )
    quick_congregant_name = forms.CharField(
        required=False,
        max_length=150,
        label="Or Quick-Add Congregant / Visitor Name",
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLS,
                "placeholder": "New non-welfare congregant/visitor full name",
            }
        ),
    )
    quick_congregant_phone = forms.CharField(
        required=False,
        max_length=30,
        label="Quick-Add Phone (Optional)",
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "0712 000 000"}),
    )

    class Meta:
        model = TitheRecord
        fields = [
            "receipt_no",
            "service_date",
            "member",
            "payment_method",
            "transaction_ref",
            "amount_kes",
            "recorded_by",
            "notes",
        ]
        widgets = {
            "service_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}),
            "payment_method": forms.Select(attrs={"class": INPUT_CLS}),
            "transaction_ref": forms.TextInput(
                attrs={"class": INPUT_CLS, "placeholder": "Required & unique for M-PESA / Bank"}
            ),
            "amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0.01"}),
            "recorded_by": forms.TextInput(attrs={"class": INPUT_CLS}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Optional tithe memo"}),
        }

    def __init__(self, *args, default_recorder: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.select_related("tier").order_by("full_name")
        self.fields["member"].required = False
        if not self.instance.pk:
            self.fields["service_date"].initial = most_recent_sunday()
            if default_recorder:
                self.fields["recorded_by"].initial = default_recorder

    def clean(self):
        cleaned = super().clean()
        member = cleaned.get("member")
        quick_name = " ".join((cleaned.get("quick_congregant_name") or "").strip().split())
        quick_phone = (cleaned.get("quick_congregant_phone") or "").strip()

        if not member and not quick_name:
            self.add_error(
                "member",
                "Select an existing Member/Congregant or enter a Quick-Add Congregant/Visitor name.",
            )
            return cleaned

        if not member and quick_name:
            existing = Member.objects.filter(full_name__iexact=quick_name).first()
            if existing:
                cleaned["member"] = existing
                self.instance.member = existing
            else:
                new_cong = Member(
                    full_name=quick_name,
                    phone_number=quick_phone,
                    is_welfare_member=False,
                    status=Member.Status.ACTIVE,
                )
                new_cong.full_clean()
                new_cong.save()
                cleaned["member"] = new_cong
                self.instance.member = new_cong
                self._created_quick_congregant = new_cong

        # Ensure model-level clean runs with resolved member
        if cleaned.get("member"):
            self.instance.member = cleaned["member"]
        return cleaned


class SundayServiceOfferingForm(forms.ModelForm):
    service_code = forms.CharField(
        required=False,
        max_length=36,
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., SUN-2026-12-13-S1)"}),
    )

    class Meta:
        model = SundayServiceOffering
        fields = [
            "service_code",
            "service_date",
            "service_type",
            "attendance_count",
            "adults_count", "youth_count", "children_count", "visitors_count",
            "preacher_name", "sermon_topic",
            "offertory_kes",
            "love_offering_kes",
            "thanksgiving_kes",
            "special_offering_kes", "special_offering_label",
            "cash_amount_kes",
            "mpesa_bank_amount_kes",
            "mpesa_batch_ref",
            "counted_by_primary",
            "counted_by_secondary",
            "notes",
        ]
        widgets = {
            "service_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "service_type": forms.Select(attrs={"class": INPUT_CLS}),
            "attendance_count": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0", "placeholder": "Optional"}),
            "adults_count": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0"}),
            "youth_count": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0"}),
            "children_count": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0"}),
            "visitors_count": forms.NumberInput(attrs={"class": INPUT_CLS, "min": "0"}),
            "preacher_name": forms.TextInput(attrs={"class": INPUT_CLS}),
            "sermon_topic": forms.TextInput(attrs={"class": INPUT_CLS}),
            "offertory_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "love_offering_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "thanksgiving_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "special_offering_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "special_offering_label": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Building / Missions / Harvest"}),
            "cash_amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "mpesa_bank_amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0"}),
            "mpesa_batch_ref": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Paybill / Till settlement batch ref"}),
            "counted_by_primary": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Primary Usher / Treasurer"}),
            "counted_by_secondary": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Verifying Usher / Elder"}),
            "notes": forms.Textarea(attrs={"class": INPUT_CLS, "rows": 2, "placeholder": "Service offering notes"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk:
            self.fields["service_date"].initial = most_recent_sunday()


class ChurchMaintenanceExpenseForm(forms.ModelForm):
    voucher_no = forms.CharField(
        required=False,
        max_length=32,
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., MNT-20261215-001)"}),
    )

    class Meta:
        model = ChurchMaintenanceExpense
        fields = [
            "voucher_no",
            "expense_date",
            "category",
            "payee_vendor",
            "description",
            "payment_method",
            "transaction_ref",
            "amount_kes",
            "approved_by",
            "notes",
        ]
        widgets = {
            "expense_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "category": forms.Select(attrs={"class": INPUT_CLS}),
            "payee_vendor": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "KPLC / Vendor / Technician"}),
            "description": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Clear expense description"}),
            "payment_method": forms.Select(attrs={"class": INPUT_CLS}),
            "transaction_ref": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "M-PESA / Cheque / Receipt ref"}),
            "amount_kes": forms.NumberInput(attrs={"class": INPUT_CLS, "step": "0.01", "min": "0.01"}),
            "approved_by": forms.TextInput(attrs={"class": INPUT_CLS}),
            "notes": forms.Textarea(attrs={"class": INPUT_CLS, "rows": 2, "placeholder": "Optional maintenance notes"}),
        }

    def __init__(self, *args, default_approver: str = "", **kwargs):
        super().__init__(*args, **kwargs)
        if not self.instance.pk and default_approver:
            self.fields["approved_by"].initial = default_approver


class SundayFundReconciliationForm(forms.ModelForm):
    class Meta:
        model = SundayFundReconciliation
        fields = ["actual_cash_float_kes", "actual_mpesa_bank_float_kes", "reconciliation_notes"]
        widgets = {
            "actual_cash_float_kes": forms.NumberInput(
                attrs={"class": INPUT_CLS, "step": "0.01", "min": "0", "placeholder": "Actual General Cash-on-Hand"}
            ),
            "actual_mpesa_bank_float_kes": forms.NumberInput(
                attrs={"class": INPUT_CLS, "step": "0.01", "min": "0", "placeholder": "Actual Church M-PESA/Bank"}
            ),
            "reconciliation_notes": forms.TextInput(
                attrs={"class": INPUT_CLS, "placeholder": "Bank / Paybill statement date"}
            ),
        }


class ChurchProjectForm(forms.ModelForm):
    class Meta:
        model = ChurchProject
        fields = ["name", "description", "target_amount_kes", "start_date", "target_date", "status", "lead_coordinator"]
        widgets = {"start_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}), "target_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"})}


class ProjectPledgeForm(forms.ModelForm):
    member = MemberChoiceField(queryset=Member.objects.none(), required=False, widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    class Meta:
        model = ProjectPledge
        fields = ["project", "member", "donor_name", "pledged_amount_kes", "pledge_date", "due_date", "notes"]
        widgets = {"member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}), "pledge_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}), "due_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"})}

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.order_by("full_name")
        for name, field in self.fields.items():
            field.widget.attrs["id"] = f"id_pledge_{name}"


class ProjectContributionForm(forms.ModelForm):
    member = MemberChoiceField(queryset=Member.objects.none(), required=False, widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    class Meta:
        model = ProjectContribution
        fields = ["project", "pledge", "member", "donor_name", "payment_date", "payment_method", "transaction_ref", "amount_kes", "recorded_by"]
        widgets = {"member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}), "payment_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"})}

    def __init__(self, *args, default_recorder="", **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.order_by("full_name")
        for name, field in self.fields.items():
            field.widget.attrs["id"] = f"id_gift_{name}"
        if default_recorder and not self.instance.pk:
            self.fields["recorded_by"].initial = default_recorder
