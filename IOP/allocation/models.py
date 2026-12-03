import uuid

from django.conf import settings
from django.db import models

from tasks.models import Task


class AllocationBatch(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='allocation_batches')
	created_at = models.DateTimeField(auto_now_add=True)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f'Allocation batch {self.pk}'


class AllocationRun(models.Model):
	class Status(models.TextChoices):
		COMPLETED = 'COMPLETED', 'Completed'
		NO_FEASIBLE = 'NO_FEASIBLE', 'No feasible candidates'
		FAILED = 'FAILED', 'Failed'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	task = models.ForeignKey(Task, on_delete=models.CASCADE, related_name='allocation_runs')
	batch = models.ForeignKey(AllocationBatch, on_delete=models.SET_NULL, null=True, blank=True, related_name='runs')
	initiated_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='allocation_runs')
	algorithm_version = models.CharField(max_length=32, default='mvp-1')
	weights_snapshot = models.JSONField(default=dict)
	status = models.CharField(max_length=12, choices=Status.choices, default=Status.COMPLETED)
	created_at = models.DateTimeField(auto_now_add=True)
	input_snapshot = models.JSONField(default=dict)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f'Allocation for {self.task} · {self.created_at:%Y-%m-%d %H:%M}'


class CandidateRecommendation(models.Model):
	class Decision(models.TextChoices):
		PENDING = 'PENDING', 'Pending review'
		APPROVED = 'APPROVED', 'Approved'
		REJECTED = 'REJECTED', 'Rejected'
		OVERRIDDEN = 'OVERRIDDEN', 'Approved with override'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	allocation_run = models.ForeignKey(AllocationRun, on_delete=models.CASCADE, related_name='recommendations')
	intern = models.ForeignKey('interns.InternProfile', on_delete=models.PROTECT, related_name='recommendations')
	eligible = models.BooleanField(default=False)
	match_score = models.DecimalField(max_digits=6, decimal_places=2, default=0)
	score_breakdown = models.JSONField(default=dict)
	exclusion_reasons = models.JSONField(default=list)
	explanation = models.TextField(blank=True)
	weekly_plan = models.JSONField(default=list)
	decision = models.CharField(max_length=10, choices=Decision.choices, default=Decision.PENDING)
	created_at = models.DateTimeField(auto_now_add=True)

	class Meta:
		ordering = ('-eligible', '-match_score', 'intern__user__last_name', 'intern__user__first_name')
		constraints = [
			models.UniqueConstraint(fields=('allocation_run', 'intern'), name='unique_run_candidate_recommendation'),
		]
		indexes = [models.Index(fields=('allocation_run', 'eligible', 'match_score'))]

	def __str__(self):
		return f'{self.intern.user} · {self.match_score}%'
