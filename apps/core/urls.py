"""URL routes for Core Directory, Auth, Healthcheck, and Audit Trail."""

from django.urls import path

from . import views
from . import operations_views
from . import void_views
from . import receipt_views

app_name = "core"

urlpatterns = [
    path("favicon.ico", views.favicon_view, name="favicon"),
    path("", views.home_view, name="home"),
    path("healthz/", views.healthz_view, name="healthz"),
    path("healthz", views.healthz_view, name="healthz_plain"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("directory/members/", views.member_list_view, name="members"),
    path("directory/members/<int:pk>/edit/", views.member_edit_view, name="member_edit"),
    path("members/<int:pk>/", operations_views.member_profile_view, name="member_profile"),
    path("directory/members/<int:pk>/override/", views.member_override_view, name="member_override"),
    path("directory/dependants/", views.dependant_list_view, name="dependants"),
    path("directory/dependants/<int:pk>/edit/", views.dependant_edit_view, name="dependant_edit"),
    path("governance/audit-logs/", views.audit_log_view, name="audit_logs"),
    path("visitors/", operations_views.visitors_view, name="visitors"),
    path("assets/", operations_views.assets_view, name="assets"),
    path("assets/export.xlsx", operations_views.assets_excel_view, name="assets_export"),
    path("pastoral-care/", operations_views.pastoral_care_view, name="pastoral_care"),
    path("events/", operations_views.events_view, name="events"),
    path("settings/", operations_views.church_settings_view, name="church_settings"),
    path("finance/void/<slug:kind>/<int:pk>/", void_views.void_financial_record_view, name="void_financial_record"),
    path("receipts/welfare/<int:pk>.pdf", receipt_views.welfare_receipt_view, name="welfare_receipt_pdf"),
    path("receipts/tithe/<int:pk>.pdf", receipt_views.tithe_receipt_view, name="tithe_receipt_pdf"),
]
