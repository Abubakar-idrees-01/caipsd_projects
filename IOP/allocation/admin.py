from django.contrib import admin

from .models import AllocationBatch, AllocationRun, CandidateRecommendation


class CandidateRecommendationInline(admin.TabularInline):
	model = CandidateRecommendation
	extra = 0
	readonly_fields = ('eligible', 'match_score', 'score_breakdown', 'exclusion_reasons', 'explanation')


@admin.register(AllocationRun)
class AllocationRunAdmin(admin.ModelAdmin):
	list_display = ('task', 'initiated_by', 'algorithm_version', 'status', 'created_at')
	list_filter = ('status', 'algorithm_version')
	search_fields = ('task__title', 'initiated_by__email')
	inlines = (CandidateRecommendationInline,)


@admin.register(AllocationBatch)
class AllocationBatchAdmin(admin.ModelAdmin):
	list_display = ('id', 'initiated_by', 'created_at')
	search_fields = ('initiated_by__email',)


@admin.register(CandidateRecommendation)
class CandidateRecommendationAdmin(admin.ModelAdmin):
	list_display = ('intern', 'allocation_run', 'eligible', 'match_score', 'decision')
	list_filter = ('eligible', 'decision')
	search_fields = ('intern__user__email', 'allocation_run__task__title')
