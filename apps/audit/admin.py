from django.contrib import admin
from .models import ActivityEvent


@admin.register(ActivityEvent)
class ActivityEventAdmin(admin.ModelAdmin):
    list_display = ('created_at', 'actor', 'action', 'target_type', 'target_id', 'success')
    list_filter = ('action', 'success', 'created_at')
    search_fields = ('action', 'summary', 'actor__username')
    readonly_fields = ('created_at', 'actor', 'action', 'target_type', 'target_id', 'summary', 'metadata', 'ip_address', 'success')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False
