"""URL routes for Pillar A: Church Welfare & MMF Treasury."""

from django.urls import path

from . import views

app_name = "welfare"

urlpatterns = [
    path("", views.welfare_dashboard_view, name="dashboard"),
    path("contributions/", views.contributions_view, name="contributions"),
    path("contributions/<int:pk>/edit/", views.contribution_edit_view, name="contribution_edit"),
    path("contributions/member-preview/", views.member_rate_preview_view, name="member_rate_preview"),
    path("mmf-treasury/", views.mmf_treasury_view, name="mmf"),
    path("mmf-treasury/<int:pk>/edit/", views.mmf_edit_view, name="mmf_edit"),
    path("disbursements/", views.disbursements_view, name="disbursements"),
    path("disbursements/<int:pk>/edit/", views.disbursement_edit_view, name="disbursement_edit"),
    path("eligibility/", views.eligibility_view, name="eligibility"),
    path("member-statement/", views.member_statement_view, name="statement"),
    path("member-statement/<int:member_pk>/pdf/", views.member_statement_pdf_view, name="statement_pdf"),
    path("exports/executive-report.pdf", views.export_dashboard_pdf_view, name="export_dashboard_pdf"),
    path("exports/welfare-workbook.xlsx", views.export_workbook_xlsx_view, name="export_workbook_xlsx"),
    path("settings/", views.settings_view, name="settings"),
    path("settings/lookups/<int:pk>/toggle/", views.toggle_lookup_option_view, name="toggle_lookup"),
]
