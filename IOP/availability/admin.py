from django.contrib import admin

from .models import AvailabilityException, AvailabilitySlot, WeeklyCapacityOverride


@admin.register(AvailabilitySlot)
class AvailabilitySlotAdmin(admin.ModelAdmin):
	list_display = ('intern', 'weekday', 'start_time', 'end_time', 'is_active')
	list_filter = ('weekday', 'is_active')
	search_fields = ('intern__user__email',)


@admin.register(AvailabilityException)
class AvailabilityExceptionAdmin(admin.ModelAdmin):
	list_display = ('intern', 'exception_type', 'start_at', 'end_at', 'reason')
	list_filter = ('exception_type',)
	search_fields = ('intern__user__email', 'reason')


@admin.register(WeeklyCapacityOverride)
class WeeklyCapacityOverrideAdmin(admin.ModelAdmin):
	list_display = ('intern', 'week_start', 'maximum_hours', 'reason')
	list_filter = ('week_start',)
	search_fields = ('intern__user__email', 'reason')
