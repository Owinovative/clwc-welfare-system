"""URL routes for Pillar B: Sunday Service Contributions & General Church Maintenance."""

from django.urls import path

from . import views
from . import operations

app_name = "sunday"

urlpatterns = [
    path("", views.sunday_dashboard_view, name="dashboard"),
    path("tithes/", views.tithes_view, name="tithes"),
    path("tithes/<int:pk>/edit/", views.tithe_edit_view, name="tithe_edit"),
    path("tithe-statement/", views.tithe_statement_view, name="tithe_statement"),
    path("tithe-statement/<int:member_pk>/pdf/", views.tithe_statement_pdf_view, name="tithe_statement_pdf"),
    path("offerings/", views.sunday_offerings_view, name="offerings"),
    path("offerings/<int:pk>/edit/", views.sunday_offering_edit_view, name="offering_edit"),
    path("maintenance-expenses/", views.maintenance_expenses_view, name="expenses"),
    path("maintenance-expenses/<int:pk>/edit/", views.maintenance_expense_edit_view, name="expense_edit"),
    path("exports/financial-report.pdf", views.export_report_pdf_view, name="export_report_pdf"),
    path("exports/sunday-maintenance.xlsx", views.export_workbook_xlsx_view, name="export_workbook_xlsx"),
    path("projects/", operations.projects_view, name="projects"),
    path("projects/<int:pk>/", operations.project_detail_view, name="project_detail"),
    path("projects/<int:pk>/report.pdf", operations.operations_pdf_view, {"kind": "project"}, name="project_report_pdf"),
    path("services/<str:service_date>/", operations.sunday_service_detail_view, name="service_detail"),
    path("services/<str:service_date>/banking-slip.pdf", operations.operations_pdf_view, {"kind": "sunday"}, name="banking_slip_pdf"),
    path("maintenance-expenses/<int:pk>/voucher.pdf", operations.operations_pdf_view, {"kind": "voucher"}, name="expense_voucher_pdf"),
]
