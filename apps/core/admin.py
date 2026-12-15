"""Django Admin configuration for Core models (with read-only enforcement on AuditLog)."""

from django.contrib import admin

from .models import AuditLog, Dependant, Member, UserProfile


@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ("user", "role", "title", "phone_number", "updated_at")
    list_filter = ("role",)
    search_fields = ("user__username", "user__email", "user__first_name", "user__last_name")

    def save_model(self, request, obj, form, change):
        super().save_model(request, obj, form, change)
        obj.sync_group_membership()


@admin.register(Member)
class MemberAdmin(admin.ModelAdmin):
    list_display = (
        "member_id",
        "full_name",
        "phone_number",
        "is_welfare_member",
        "tier",
        "status",
        "pastoral_override",
        "join_date",
    )
    list_filter = ("is_welfare_member", "status", "tier", "pastoral_override")
    search_fields = ("member_id", "full_name", "phone_number")


@admin.register(Dependant)
class DependantAdmin(admin.ModelAdmin):
    list_display = ("dependant_id", "dependant_name", "relationship", "member", "date_added")
    list_filter = ("relationship",)
    search_fields = ("dependant_id", "dependant_name", "member__full_name", "member__member_id")


@admin.register(AuditLog)
class AuditLogAdmin(admin.ModelAdmin):
    list_display = ("timestamp", "username_snapshot", "role_snapshot", "fund_pillar", "action", "model_name", "object_repr")
    list_filter = ("fund_pillar", "action", "model_name")
    search_fields = ("username_snapshot", "object_repr", "object_id")
    readonly_fields = (
        "timestamp",
        "user",
        "username_snapshot",
        "role_snapshot",
        "action",
        "fund_pillar",
        "model_name",
        "object_id",
        "object_repr",
        "changes_json",
        "ip_address",
    )

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
