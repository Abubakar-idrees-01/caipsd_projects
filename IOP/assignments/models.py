import uuid
from decimal import Decimal

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q
from django.utils import timezone

from interns.models import InternProfile
from tasks.models import Task


def offer_expiry_default():
	return timezone.now() + timezone.timedelta(hours=48)


class TaskAssignment(models.Model):
	class Status(models.TextChoices):
		OFFERED = 'OFFERED', 'Awaiting response'
		ACCEPTED = 'ACCEPTED', 'Accepted'
		IN_PROGRESS = 'IN_PROGRESS', 'In progress'
		COMPLETED = 'COMPLETED', 'Completed'
		DECLINED = 'DECLINED', 'Declined'
		EXPIRED = 'EXPIRED', 'Expired'
		CANCELLED = 'CANCELLED', 'Cancelled'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	task = models.ForeignKey(Task, on_delete=models.PROTECT, related_name='assignments')
	intern = models.ForeignKey(InternProfile, on_delete=models.PROTECT, related_name='assignments')
	recommendation = models.ForeignKey(
		'allocation.CandidateRecommendation',
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='assignments',
	)
	allocated_hours = models.DecimalField(
		max_digits=6,
		decimal_places=2,
		validators=[MinValueValidator(Decimal('0.01'))],
	)
	status = models.CharField(max_length=12, choices=Status.choices, default=Status.OFFERED)
	offer_expires_at = models.DateTimeField(default=offer_expiry_default)
	approved_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='approved_assignments')
	assigned_at = models.DateTimeField(auto_now_add=True)
	completed_at = models.DateTimeField(null=True, blank=True)
	override_reason = models.TextField(blank=True)
	closed_reason = models.TextField(blank=True)
	replaced_by = models.ForeignKey('self', on_delete=models.SET_NULL, null=True, blank=True, related_name='replaces')

	class Meta:
		ordering = ('-assigned_at',)
		indexes = [models.Index(fields=('intern', 'status')), models.Index(fields=('task', 'status'))]
		constraints = [
			models.CheckConstraint(condition=Q(allocated_hours__gt=0), name='assignment_has_positive_hours'),
		]

	@property
	def is_offer_expired(self):
		return self.status == self.Status.OFFERED and self.offer_expires_at <= timezone.now()

	def __str__(self):
		return f'{self.task} → {self.intern.user} ({self.get_status_display()})'


class AssignmentWeeklyHours(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	assignment = models.ForeignKey(TaskAssignment, on_delete=models.CASCADE, related_name='weekly_hours')
	week_start = models.DateField(help_text='Monday of the week the hours are reserved.')
	hours = models.DecimalField(max_digits=6, decimal_places=2, validators=[MinValueValidator(Decimal('0.01'))])

	class Meta:
		ordering = ('week_start',)
		constraints = [
			models.UniqueConstraint(fields=('assignment', 'week_start'), name='unique_assignment_week_hours'),
			models.CheckConstraint(condition=Q(hours__gt=0), name='assignment_week_has_positive_hours'),
			models.CheckConstraint(condition=Q(week_start__week_day=2), name='assignment_week_starts_monday'),
		]

	def __str__(self):
		return f'{self.assignment} · {self.week_start}: {self.hours}h'


class AssignmentSession(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	assignment = models.ForeignKey(TaskAssignment, on_delete=models.CASCADE, related_name='sessions')
	start_at = models.DateTimeField()
	end_at = models.DateTimeField()

	class Meta:
		ordering = ('start_at',)
		constraints = [
			models.CheckConstraint(condition=Q(start_at__lt=models.F('end_at')), name='valid_assignment_session_range'),
		]

	def __str__(self):
		return f'{self.assignment}: {self.start_at}–{self.end_at}'


class TaskProgressUpdate(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	assignment = models.ForeignKey(TaskAssignment, on_delete=models.CASCADE, related_name='progress_updates')
	updated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='task_progress_updates')
	progress_percentage = models.PositiveSmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(100)])
	hours_spent = models.DecimalField(
		max_digits=6,
		decimal_places=2,
		default=0,
		validators=[MinValueValidator(Decimal('0'))],
	)
	comment = models.TextField(blank=True)
	created_at = models.DateTimeField(auto_now_add=True)

	class Meta:
		ordering = ('-created_at',)
		constraints = [
			models.CheckConstraint(condition=Q(progress_percentage__lte=100), name='valid_task_progress_percentage'),
			models.CheckConstraint(condition=Q(hours_spent__gte=0), name='nonnegative_task_progress_hours'),
		]

	def __str__(self):
		return f'{self.assignment}: {self.progress_percentage}%'


class CompletionFeedback(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	assignment = models.OneToOneField(TaskAssignment, on_delete=models.CASCADE, related_name='feedback')
	rated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='completion_feedback')
	rating = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
	on_time = models.BooleanField()
	comment = models.TextField(blank=True)
	suggested_proficiency_change = models.SmallIntegerField(null=True, blank=True, validators=[MinValueValidator(-1), MaxValueValidator(1)])

	class Meta:
		constraints = [
			models.CheckConstraint(condition=Q(rating__gte=1, rating__lte=5), name='valid_completion_feedback_rating'),
			models.CheckConstraint(
				condition=Q(suggested_proficiency_change__isnull=True)
				| Q(suggested_proficiency_change__in=(-1, 0, 1)),
				name='valid_proficiency_feedback_change',
			),
		]

	def __str__(self):
		return f'{self.assignment}: {self.rating}/5'
