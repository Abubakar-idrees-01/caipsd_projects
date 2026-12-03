from django.contrib import admin

from .models import ActivityLog


@admin.register(ActivityLog)
class ActivityLogAdmin(admin.ModelAdmin):
	list_display = ('action', 'entity_type', 'entity_id', 'actor', 'created_at')
	list_filter = ('action', 'entity_type', 'created_at')
	search_fields = ('action', 'entity_type', 'entity_id', 'actor__email')
	readonly_fields = ('actor', 'action', 'entity_type', 'entity_id', 'metadata', 'created_at')

	def has_add_permission(self, request):
		return False

	def has_change_permission(self, request, obj=None):
		return False
