import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from interns.models import Skill
from teams.models import Team


class Task(models.Model):
	class Priority(models.TextChoices):
		LOW = 'LOW', 'Low'
		MEDIUM = 'MEDIUM', 'Medium'
		HIGH = 'HIGH', 'High'
		CRITICAL = 'CRITICAL', 'Critical'

	class SchedulingType(models.TextChoices):
		FLEXIBLE = 'FLEXIBLE', 'Flexible'
		FIXED = 'FIXED', 'Fixed time'

	class Status(models.TextChoices):
		DRAFT = 'DRAFT', 'Draft'
		OPEN = 'OPEN', 'Open'
		ASSIGNED = 'ASSIGNED', 'Assigned'
		COMPLETED = 'COMPLETED', 'Completed'
		CANCELLED = 'CANCELLED', 'Cancelled'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	team = models.ForeignKey(Team, on_delete=models.PROTECT, related_name='tasks')
	created_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='created_tasks')
	reassignment_of = models.ForeignKey(
		'assignments.TaskAssignment',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='reassignment_tasks',
	)
	title = models.CharField(max_length=180)
	description = models.TextField()
	priority = models.CharField(max_length=10, choices=Priority.choices, default=Priority.MEDIUM)
	scheduling_type = models.CharField(max_length=10, choices=SchedulingType.choices, default=SchedulingType.FLEXIBLE)
	start_at = models.DateTimeField(null=True, blank=True)
	deadline = models.DateTimeField()
	required_interns = models.PositiveSmallIntegerField(default=1, validators=[MinValueValidator(1), MaxValueValidator(100)])
	hours_per_intern = models.DecimalField(
		max_digits=6,
		decimal_places=2,
		validators=[MinValueValidator(Decimal('0.25')), MaxValueValidator(Decimal('1000'))],
	)
	min_session_minutes = models.PositiveSmallIntegerField(default=60, validators=[MinValueValidator(1), MaxValueValidator(10080)])
	needs_continuous_block = models.BooleanField(default=False)
	is_training = models.BooleanField(default=False)
	status = models.CharField(max_length=10, choices=Status.choices, default=Status.DRAFT)
	created_at = models.DateTimeField(auto_now_add=True)
	updated_at = models.DateTimeField(auto_now=True)

	class Meta:
		ordering = ('deadline', '-priority', 'created_at')
		constraints = [
			models.CheckConstraint(condition=Q(required_interns__gte=1), name='task_requires_interns'),
			models.CheckConstraint(condition=Q(hours_per_intern__gt=0), name='task_has_positive_effort'),
			models.CheckConstraint(
				condition=Q(scheduling_type='FLEXIBLE') | Q(start_at__isnull=False),
				name='fixed_task_has_start_time',
			),
		]

	def __str__(self):
		return self.title


class TaskSkillRequirement(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='skill_requirements')
	skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name='task_requirements')
	minimum_proficiency = models.PositiveSmallIntegerField(
		default=1,
		validators=[MinValueValidator(1), MaxValueValidator(5)],
	)
	is_mandatory = models.BooleanField(default=True)
	require_verified = models.BooleanField(default=False)

	class Meta:
		ordering = ('skill__name',)
		constraints = [
			models.UniqueConstraint(fields=('task', 'skill'), name='unique_task_skill_requirement'),
			models.CheckConstraint(
				condition=Q(minimum_proficiency__gte=1, minimum_proficiency__lte=5),
				name='valid_task_skill_proficiency',
			),
		]

	def __str__(self):
		return f'{self.task}: {self.skill} ({self.minimum_proficiency}/5)'


class TaskTimeSlot(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='time_slots')
	start_at = models.DateTimeField()
	end_at = models.DateTimeField()
	required = models.BooleanField(default=True)

	class Meta:
		ordering = ('start_at',)
		constraints = [
			models.CheckConstraint(condition=Q(start_at__lt=models.F('end_at')), name='valid_task_time_slot_range'),
		]

	def __str__(self):
		return f'{self.task}: {self.start_at}–{self.end_at}'
