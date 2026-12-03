import uuid

from django.conf import settings
from django.db import models
from django.db.models import Q
from django.utils import timezone


class Team(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	name = models.CharField(max_length=120, unique=True)
	description = models.TextField(blank=True)
	is_active = models.BooleanField(default=True)
	created_at = models.DateTimeField(auto_now_add=True)

	class Meta:
		ordering = ('name',)

	def __str__(self):
		return self.name


class TeamMembership(models.Model):
	class Role(models.TextChoices):
		LEAD = 'LEAD', 'Team lead'
		INTERN = 'INTERN', 'Intern'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	user = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='memberships')
	team = models.ForeignKey(Team, on_delete=models.CASCADE, related_name='memberships')
	role = models.CharField(max_length=10, choices=Role.choices)
	joined_at = models.DateTimeField(default=timezone.now)
	is_active = models.BooleanField(default=True)
	left_at = models.DateTimeField(null=True, blank=True)

	class Meta:
		ordering = ('team__name', 'user__email')
		constraints = [
			models.UniqueConstraint(fields=('user', 'team'), name='unique_user_team_membership'),
			models.CheckConstraint(condition=Q(role__in=('LEAD', 'INTERN')), name='valid_team_membership_role'),
		]
		indexes = [models.Index(fields=('team', 'role', 'is_active'))]

	def __str__(self):
		return f'{self.user} · {self.team} ({self.get_role_display()})'
