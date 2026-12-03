from django.contrib import admin

from .models import InternProfile, InternSkill, Skill


class InternSkillInline(admin.TabularInline):
	model = InternSkill
	extra = 0
	autocomplete_fields = ('skill', 'verified_by')


@admin.register(InternProfile)
class InternProfileAdmin(admin.ModelAdmin):
	list_display = ('user', 'experience_level', 'default_weekly_capacity', 'timezone')
	search_fields = ('user__email', 'user__first_name', 'user__last_name')
	list_filter = ('experience_level', 'timezone')
	inlines = (InternSkillInline,)


@admin.register(Skill)
class SkillAdmin(admin.ModelAdmin):
	list_display = ('name', 'category', 'is_active')
	list_filter = ('category', 'is_active')
	search_fields = ('name', 'category')


@admin.register(InternSkill)
class InternSkillAdmin(admin.ModelAdmin):
	list_display = ('intern', 'skill', 'proficiency', 'verification_status', 'verified_by')
	list_filter = ('verification_status', 'skill__category')
	search_fields = ('intern__user__email', 'skill__name')
