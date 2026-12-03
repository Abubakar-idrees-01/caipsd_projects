from django.contrib import admin

from .models import Task, TaskSkillRequirement, TaskTimeSlot


class TaskSkillRequirementInline(admin.TabularInline):
	model = TaskSkillRequirement
	extra = 0
	autocomplete_fields = ('skill',)


class TaskTimeSlotInline(admin.TabularInline):
	model = TaskTimeSlot
	extra = 0


@admin.register(Task)
class TaskAdmin(admin.ModelAdmin):
	list_display = ('title', 'team', 'priority', 'scheduling_type', 'status', 'deadline')
	list_filter = ('status', 'priority', 'scheduling_type', 'team')
	search_fields = ('title', 'description', 'team__name')
	autocomplete_fields = ('team', 'created_by')
	inlines = (TaskSkillRequirementInline, TaskTimeSlotInline)


@admin.register(TaskSkillRequirement)
class TaskSkillRequirementAdmin(admin.ModelAdmin):
	list_display = ('task', 'skill', 'minimum_proficiency', 'is_mandatory', 'require_verified')
	list_filter = ('is_mandatory', 'require_verified', 'skill__category')
	search_fields = ('task__title', 'skill__name')
