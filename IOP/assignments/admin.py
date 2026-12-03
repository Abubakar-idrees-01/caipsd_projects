from django.contrib import admin

from .models import AssignmentSession, AssignmentWeeklyHours, CompletionFeedback, TaskAssignment, TaskProgressUpdate


class AssignmentWeeklyHoursInline(admin.TabularInline):
	model = AssignmentWeeklyHours
	extra = 0


class AssignmentSessionInline(admin.TabularInline):
	model = AssignmentSession
	extra = 0


@admin.register(TaskAssignment)
class TaskAssignmentAdmin(admin.ModelAdmin):
	list_display = ('task', 'intern', 'allocated_hours', 'status', 'offer_expires_at', 'assigned_at')
	list_filter = ('status', 'task__team')
	search_fields = ('task__title', 'intern__user__email')
	autocomplete_fields = ('task', 'intern', 'approved_by', 'recommendation')
	inlines = (AssignmentWeeklyHoursInline, AssignmentSessionInline)


@admin.register(TaskProgressUpdate)
class TaskProgressUpdateAdmin(admin.ModelAdmin):
	list_display = ('assignment', 'progress_percentage', 'hours_spent', 'updated_by', 'created_at')
	list_filter = ('progress_percentage',)
	search_fields = ('assignment__task__title', 'updated_by__email', 'comment')


@admin.register(CompletionFeedback)
class CompletionFeedbackAdmin(admin.ModelAdmin):
	list_display = ('assignment', 'rated_by', 'rating', 'on_time')
	list_filter = ('rating', 'on_time')
	search_fields = ('assignment__task__title', 'rated_by__email')
