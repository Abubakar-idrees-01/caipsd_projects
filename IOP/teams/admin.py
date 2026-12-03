from django.contrib import admin

from .models import Team, TeamMembership


class TeamMembershipInline(admin.TabularInline):
	model = TeamMembership
	extra = 0


@admin.register(Team)
class TeamAdmin(admin.ModelAdmin):
	list_display = ('name', 'is_active', 'created_at')
	list_filter = ('is_active',)
	search_fields = ('name',)
	inlines = (TeamMembershipInline,)


@admin.register(TeamMembership)
class TeamMembershipAdmin(admin.ModelAdmin):
	list_display = ('user', 'team', 'role', 'is_active', 'joined_at')
	list_filter = ('role', 'is_active', 'team')
	search_fields = ('user__email', 'team__name')
