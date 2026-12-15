"""Forms for Core Authentication, Member & Congregant Directory, Dependants, and RBAC."""

from __future__ import annotations

from django import forms
from django.contrib.auth import authenticate, get_user_model

from apps.welfare.models import WelfareTier, get_lookup_choices

from .models import (
    ChurchAnnouncementEvent, ChurchAsset, ChurchProfile, Dependant, Member,
    PastoralCareRecord, RoleChoices, UserProfile, VisitorRecord,
)

INPUT_CLS = (
    "w-full rounded border border-[#E5E7EB] bg-white px-3 py-2 text-sm text-slate-900 "
    "focus:border-[#7E1315] focus:outline-none focus:ring-1 focus:ring-[#7E1315]"
)
CHECKBOX_CLS = "h-4 w-4 rounded border-[#E5E7EB] text-[#7E1315] focus:ring-[#7E1315]"


class MemberChoiceField(forms.ModelChoiceField):
    def label_from_instance(self, obj):
        suffix = f" · {obj.phone_number}" if obj.phone_number else ""
        return f"{obj.full_name} ({obj.member_id}){suffix}"


class EmailOrUsernameLoginForm(forms.Form):
    identifier = forms.CharField(
        label="Email or Username",
        max_length=150,
        widget=forms.TextInput(
            attrs={
                "class": INPUT_CLS,
                "placeholder": "treasury@clwc-iphca.org or username",
                "autocomplete": "username",
                "autofocus": True,
            }
        ),
    )
    password = forms.CharField(
        label="Password",
        widget=forms.PasswordInput(
            attrs={
                "class": INPUT_CLS,
                "placeholder": "Enter your password",
                "autocomplete": "current-password",
            }
        ),
    )

    def __init__(self, request=None, *args, **kwargs):
        self.request = request
        self.user_cache = None
        super().__init__(*args, **kwargs)

    def clean(self):
        cleaned = super().clean()
        ident = (cleaned.get("identifier") or "").strip()
        pwd = cleaned.get("password") or ""
        if ident and pwd:
            User = get_user_model()
            username = ident
            if "@" in ident:
                matched = User.objects.filter(email__iexact=ident).first()
                if matched:
                    username = matched.get_username()
            self.user_cache = authenticate(self.request, username=username, password=pwd)
            if self.user_cache is None:
                raise forms.ValidationError(
                    "Invalid credentials. Check your username/email and password."
                )
            if not self.user_cache.is_active:
                raise forms.ValidationError("This user account is currently inactive.")
        return cleaned

    def get_user(self):
        return self.user_cache


class MemberForm(forms.ModelForm):
    member_id = forms.CharField(
        required=False,
        max_length=32,
        help_text="Leave blank to auto-assign (CLWC-XXX for Welfare or CONG-XXX for General Congregants).",
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., CLWC-013)"}),
    )

    class Meta:
        model = Member
        fields = [
            "member_id",
            "full_name",
            "phone_number",
            "is_welfare_member",
            "tier",
            "join_date",
            "status",
            "pastoral_override",
            "override_reason",
            "notes",
            "ministry_department", "date_of_birth", "marital_status", "baptism_status",
            "residential_area", "emergency_contact_name", "emergency_contact_phone",
        ]
        widgets = {
            "full_name": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Full Name (three names preferred)"}),
            "phone_number": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "0712 345 678"}),
            "is_welfare_member": forms.CheckboxInput(attrs={"class": CHECKBOX_CLS}),
            "tier": forms.Select(attrs={"class": INPUT_CLS}),
            "join_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "status": forms.Select(attrs={"class": INPUT_CLS}),
            "pastoral_override": forms.Select(attrs={"class": INPUT_CLS}),
            "override_reason": forms.TextInput(
                attrs={"class": INPUT_CLS, "placeholder": "Required when Force Eligible is selected"}
            ),
            "notes": forms.Textarea(attrs={"class": INPUT_CLS, "rows": 2, "placeholder": "Optional directory notes"}),
            "ministry_department": forms.Select(attrs={"class": INPUT_CLS}, choices=[("General", "General"), ("Choir & Praise", "Choir & Praise"), ("Ushers & Protocol", "Ushers & Protocol"), ("Youth Ministry", "Youth Ministry"), ("Men's Fellowship", "Men's Fellowship"), ("Ladies Fellowship", "Ladies Fellowship"), ("Sunday School", "Sunday School"), ("Media & Sound", "Media & Sound"), ("Intercessory", "Intercessory"), ("Elders & Deacons", "Elders & Deacons")]),
            "date_of_birth": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "marital_status": forms.Select(attrs={"class": INPUT_CLS}, choices=[("", "Not recorded"), ("Single", "Single"), ("Married", "Married"), ("Widowed", "Widowed"), ("Other", "Other")]),
            "baptism_status": forms.Select(attrs={"class": INPUT_CLS}, choices=[("Baptized", "Baptized"), ("In Class", "In Class"), ("Not Yet", "Not Yet"), ("Unknown", "Unknown")]),
            "residential_area": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Estate / area"}),
            "emergency_contact_name": forms.TextInput(attrs={"class": INPUT_CLS}),
            "emergency_contact_phone": forms.TextInput(attrs={"class": INPUT_CLS, "type": "tel"}),
        }

    def __init__(self, *args, allow_override_edit: bool = False, **kwargs):
        self.allow_override_edit = allow_override_edit
        super().__init__(*args, **kwargs)
        self.fields["tier"].queryset = WelfareTier.objects.all().order_by("sort_order", "name")
        self.fields["tier"].required = False
        if not allow_override_edit:
            self.fields["pastoral_override"].disabled = True
            self.fields["override_reason"].disabled = True


class PastoralOverrideForm(forms.ModelForm):
    class Meta:
        model = Member
        fields = ["pastoral_override", "override_reason"]
        widgets = {
            "pastoral_override": forms.Select(attrs={"class": INPUT_CLS}),
            "override_reason": forms.TextInput(
                attrs={
                    "class": INPUT_CLS,
                    "placeholder": "Document pastoral care / committee minute reference",
                }
            ),
        }


class DependantForm(forms.ModelForm):
    member = MemberChoiceField(queryset=Member.objects.none(), widget=forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}))
    dependant_id = forms.CharField(
        required=False,
        max_length=32,
        widget=forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Auto-generated (e.g., DEP-016)"}),
    )
    relationship = forms.ChoiceField(
        choices=[],
        widget=forms.Select(attrs={"class": INPUT_CLS}),
    )

    class Meta:
        model = Dependant
        fields = ["dependant_id", "member", "dependant_name", "relationship", "date_added", "notes"]
        widgets = {
            "member": forms.Select(attrs={"class": INPUT_CLS, "data-searchable-member": "true"}),
            "dependant_name": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Relative's Full Name"}),
            "date_added": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "notes": forms.TextInput(attrs={"class": INPUT_CLS, "placeholder": "Optional notes (e.g., school, county)"}),
        }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.fields["member"].queryset = Member.objects.filter(is_welfare_member=True).order_by("full_name")
        rel_choices = get_lookup_choices("relationship")
        if self.instance and self.instance.pk and self.instance.relationship:
            existing_vals = {c[0] for c in rel_choices}
            if self.instance.relationship not in existing_vals:
                rel_choices.append((self.instance.relationship, self.instance.relationship))
        self.fields["relationship"].choices = rel_choices


class StaffAccountForm(forms.Form):
    username = forms.CharField(max_length=150, widget=forms.TextInput(attrs={"class": INPUT_CLS}))
    full_name = forms.CharField(max_length=150, required=False, widget=forms.TextInput(attrs={"class": INPUT_CLS}))
    email = forms.EmailField(widget=forms.EmailInput(attrs={"class": INPUT_CLS}))
    role = forms.ChoiceField(choices=RoleChoices.choices, widget=forms.Select(attrs={"class": INPUT_CLS}))
    title = forms.CharField(max_length=100, required=False, widget=forms.TextInput(attrs={"class": INPUT_CLS}))
    password = forms.CharField(
        min_length=10,
        widget=forms.PasswordInput(attrs={"class": INPUT_CLS, "placeholder": "Min 10 characters", "autocomplete": "new-password"}),
    )

    def clean_username(self):
        uname = self.cleaned_data["username"].strip()
        User = get_user_model()
        if User.objects.filter(username__iexact=uname).exists():
            raise forms.ValidationError("This username is already registered.")
        return uname

    def save(self):
        User = get_user_model()
        full = (self.cleaned_data.get("full_name") or "").strip().split(" ", 1)
        first_name = full[0] if full else ""
        last_name = full[1] if len(full) > 1 else ""
        role = self.cleaned_data["role"]
        user = User.objects.create_user(
            username=self.cleaned_data["username"],
            email=self.cleaned_data["email"],
            password=self.cleaned_data["password"],
            first_name=first_name,
            last_name=last_name,
            is_staff=(role == RoleChoices.SUPER_ADMIN),
            is_superuser=(role == RoleChoices.SUPER_ADMIN),
        )
        profile, _ = UserProfile.objects.get_or_create(user=user)
        profile.role = role
        profile.title = self.cleaned_data.get("title") or role
        profile.save()
        profile.sync_group_membership()
        return user


class ChurchProfileForm(forms.ModelForm):
    class Meta:
        model = ChurchProfile
        exclude = ["updated_at"]
        widgets = {field: forms.TextInput(attrs={"class": INPUT_CLS}) for field in (
            "church_name", "motto_or_tagline", "sanctuary_location", "phone_contact", "email_contact",
            "welfare_paybill_or_till", "welfare_account_name", "church_paybill_or_till", "church_account_name",
            "senior_pastor_name", "treasurer_name", "welfare_chair_name", "church_secretary_name",
        )}


class VisitorRecordForm(forms.ModelForm):
    class Meta:
        model = VisitorRecord
        exclude = ["created_at", "updated_at", "linked_member"]
        widgets = {"visit_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"})}


class ChurchAssetForm(forms.ModelForm):
    class Meta:
        model = ChurchAsset
        exclude = ["created_at", "updated_at", "asset_code"]
        widgets = {"purchase_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"})}


class PastoralCareForm(forms.ModelForm):
    class Meta:
        model = PastoralCareRecord
        exclude = ["created_at", "updated_at"]
        widgets = {
            "logged_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "follow_up_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "summary": forms.Textarea(attrs={"class": INPUT_CLS, "rows": 3}),
        }


class ChurchAnnouncementEventForm(forms.ModelForm):
    class Meta:
        model = ChurchAnnouncementEvent
        exclude = ["created_at", "updated_at"]
        widgets = {
            "event_date": forms.DateInput(attrs={"class": INPUT_CLS, "type": "date"}),
            "start_time": forms.TimeInput(attrs={"class": INPUT_CLS, "type": "time"}),
        }
