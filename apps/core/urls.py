"""URL routes for Core Directory, Auth, Healthcheck, and Audit Trail."""

from django.urls import path

from . import views

app_name = "core"

urlpatterns = [
    path("", views.home_view, name="home"),
    path("healthz/", views.healthz_view, name="healthz"),
    path("login/", views.login_view, name="login"),
    path("logout/", views.logout_view, name="logout"),
    path("directory/members/", views.member_list_view, name="members"),
    path("directory/members/<int:pk>/edit/", views.member_edit_view, name="member_edit"),
    path("directory/members/<int:pk>/override/", views.member_override_view, name="member_override"),
    path("directory/dependants/", views.dependant_list_view, name="dependants"),
    path("directory/dependants/<int:pk>/edit/", views.dependant_edit_view, name="dependant_edit"),
    path("governance/audit-logs/", views.audit_log_view, name="audit_logs"),
]
