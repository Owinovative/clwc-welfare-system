"""Root URL configuration for CLWC IPHCA."""

from django.contrib import admin
from django.urls import include, path

admin.site.site_header = "CLWC IPHCA Administration"
admin.site.site_title = "CLWC IPHCA Admin"
admin.site.index_title = "Stewardship & Governance Administration"

urlpatterns = [
    path("django-admin/", admin.site.urls),
    path("welfare/", include("apps.welfare.urls")),
    path("sunday/", include("apps.sunday.urls")),
    path("", include("apps.core.urls")),
]
