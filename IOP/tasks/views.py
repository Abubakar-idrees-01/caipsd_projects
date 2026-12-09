from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from allocation.engine import approve_recommendation, reject_recommendation, run_allocation
from allocation.models import AllocationRun, CandidateRecommendation
from audit.models import ActivityLog
from assignments.forms import CompletionFeedbackForm
from assignments.models import CompletionFeedback, TaskAssignment
from notifications.models import Notification
from teams.models import TeamMembership

from .forms import TaskForm, TaskSkillRequirementFormSet, TaskTimeSlotFormSet
from .models import Task


def _lead_memberships(user):
	return TeamMembership.objects.filter(
		user=user,
		role=TeamMembership.Role.LEAD,
		is_active=True,
		team__is_active=True,
	).select_related('team')


def _require_task_lead(user, task):
	if not _lead_memberships(user).filter(team=task.team).exists():
		raise PermissionDenied('You do not lead this task team.')


@login_required
def task_list(request):
	memberships = _lead_memberships(request.user)
	team_ids = memberships.values_list('team_id', flat=True)
	tasks = Task.objects.filter(team_id__in=team_ids).select_related('team').order_by('deadline')
	return render(request, 'tasks/task_list.html', {
		'tasks': tasks,
		'team_count': memberships.count(),
		'open_count': tasks.filter(status=Task.Status.OPEN).count(),
		'draft_count': tasks.filter(status=Task.Status.DRAFT).count(),
	})


@login_required
def task_create(request):
	if request.method == 'POST':
		form = TaskForm(request.POST, user=request.user)
		time_slots = TaskTimeSlotFormSet(request.POST, prefix='time_slots')
		skill_requirements = TaskSkillRequirementFormSet(request.POST, prefix='skills')
		task_form_valid = form.is_valid()
		slots_valid = time_slots.is_valid()
		skills_valid = skill_requirements.is_valid()
		forms_valid = task_form_valid and slots_valid and skills_valid
		if forms_valid:
			fixed_slots = [slot for slot in time_slots.cleaned_data if slot and not slot.get('DELETE') and slot.get('start_at')]
			if form.cleaned_data['scheduling_type'] == Task.SchedulingType.FIXED and not fixed_slots:
				time_slots._non_form_errors = time_slots.error_class(['Fixed-time tasks need at least one required session.'])
				forms_valid = False
		if forms_valid:
			with transaction.atomic():
				task = form.save(commit=False)
				if not _lead_memberships(request.user).filter(team=task.team).exists():
					raise PermissionDenied('You do not lead the selected team.')
				task.created_by = request.user
				task.save()
				time_slots.instance = task
				skill_requirements.instance = task
				time_slots.save()
				skill_requirements.save()
				ActivityLog.objects.create(
					actor=request.user,
					action='task.created',
					entity_type='Task',
					entity_id=str(task.pk),
					metadata={'team_id': str(task.team_id), 'status': task.status},
				)
			messages.success(request, 'Task created successfully.')
			return redirect('task-list')
	else:
		form = TaskForm(user=request.user)
		time_slots = TaskTimeSlotFormSet(prefix='time_slots')
		skill_requirements = TaskSkillRequirementFormSet(prefix='skills')
	return render(request, 'tasks/task_form.html', {
		'form': form,
		'time_slots': time_slots,
		'skill_requirements': skill_requirements,
	})


@login_required
def task_edit(request, task_id):
	task = get_object_or_404(Task.objects.select_related('team'), pk=task_id)
	_require_task_lead(request.user, task)
	if task.status not in (Task.Status.DRAFT, Task.Status.OPEN) or task.assignments.exists() or task.allocation_runs.exists():
		messages.error(request, 'Only draft or open tasks with no assignments or allocation runs can be edited. Create a new allocation run after saving changes.')
		return redirect('task-list')

	if request.method == 'POST':
		form = TaskForm(request.POST, instance=task, user=request.user)
		time_slots = TaskTimeSlotFormSet(request.POST, instance=task, prefix='time_slots')
		skill_requirements = TaskSkillRequirementFormSet(request.POST, instance=task, prefix='skills')
		task_form_valid = form.is_valid()
		slots_valid = time_slots.is_valid()
		skills_valid = skill_requirements.is_valid()
		forms_valid = task_form_valid and slots_valid and skills_valid
		if forms_valid:
			fixed_slots = [slot for slot in time_slots.cleaned_data if slot and not slot.get('DELETE') and slot.get('start_at')]
			if form.cleaned_data['scheduling_type'] == Task.SchedulingType.FIXED and not fixed_slots:
				time_slots._non_form_errors = time_slots.error_class(['Fixed-time tasks need at least one required session.'])
				forms_valid = False
		if forms_valid:
			with transaction.atomic():
				locked_task = Task.objects.select_for_update().get(pk=task.pk)
				if locked_task.status not in (Task.Status.DRAFT, Task.Status.OPEN) or locked_task.assignments.exists() or locked_task.allocation_runs.exists():
					messages.error(request, 'This task became unavailable for editing. Refresh the task list.')
					return redirect('task-list')
				updated_task = form.save(commit=False)
				if not _lead_memberships(request.user).filter(team=updated_task.team).exists():
					raise PermissionDenied('You do not lead the selected team.')
				updated_task.save()
				time_slots.instance = updated_task
				skill_requirements.instance = updated_task
				time_slots.save()
				skill_requirements.save()
				ActivityLog.objects.create(
					actor=request.user,
					action='task.updated',
					entity_type='Task',
					entity_id=str(updated_task.pk),
					metadata={'team_id': str(updated_task.team_id), 'status': updated_task.status},
				)
			messages.success(request, 'Task changes saved.')
			return redirect('task-list')
	else:
		form = TaskForm(instance=task, user=request.user)
		time_slots = TaskTimeSlotFormSet(instance=task, prefix='time_slots')
		skill_requirements = TaskSkillRequirementFormSet(instance=task, prefix='skills')
	return render(request, 'tasks/task_form.html', {
		'task': task,
		'form': form,
		'time_slots': time_slots,
		'skill_requirements': skill_requirements,
	})


@login_required
def task_cancel(request, task_id):
	task = get_object_or_404(Task.objects.select_related('team'), pk=task_id)
	_require_task_lead(request.user, task)
	if task.status not in (Task.Status.DRAFT, Task.Status.OPEN) or task.assignments.exists():
		messages.error(request, 'Only draft or open tasks without assignment history can be cancelled here.')
		return redirect('task-list')
	if request.method == 'POST':
		reason = request.POST.get('reason', '').strip()
		if not reason:
			messages.error(request, 'Add a reason before cancelling this task.')
			return render(request, 'tasks/task_cancel.html', {'task': task})
		with transaction.atomic():
			locked_task = Task.objects.select_for_update().get(pk=task.pk)
			if locked_task.status not in (Task.Status.DRAFT, Task.Status.OPEN) or locked_task.assignments.exists():
				messages.error(request, 'This task became unavailable for cancellation.')
				return redirect('task-list')
			locked_task.status = Task.Status.CANCELLED
			locked_task.save(update_fields=('status', 'updated_at'))
			ActivityLog.objects.create(
				actor=request.user,
				action='task.cancelled',
				entity_type='Task',
				entity_id=str(task.pk),
				metadata={'team_id': str(task.team_id), 'reason': reason},
			)
		messages.success(request, 'Task cancelled and recorded in the activity log.')
		return redirect('task-list')
	return render(request, 'tasks/task_cancel.html', {'task': task})


@login_required
def task_allocation(request, task_id):
	task = get_object_or_404(Task.objects.select_related('team'), pk=task_id)
	_require_task_lead(request.user, task)
	if request.method == 'POST':
		try:
			run = run_allocation(task, initiated_by=request.user)
		except ValidationError as error:
			messages.error(request, error.messages[0])
			return redirect('task-allocation', task_id=task.pk)
		ActivityLog.objects.create(
			actor=request.user,
			action='allocation.run_created',
			entity_type='AllocationRun',
			entity_id=str(run.pk),
			metadata={'task_id': str(task.pk), 'status': run.status},
		)
		messages.success(request, 'Recommendations generated.' if run.status == AllocationRun.Status.COMPLETED else 'No feasible candidates found. Review the reasons below.')
		return redirect('task-allocation', task_id=task.pk)

	run = task.allocation_runs.first()
	active_assignments = task.assignments.filter(
		status__in=(TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS),
	).select_related('intern__user').prefetch_related('progress_updates').order_by('-assigned_at')
	completed_assignments = task.assignments.filter(
		status=TaskAssignment.Status.COMPLETED,
	).select_related('intern__user').order_by('-completed_at', '-assigned_at')
	feedback_by_assignment = {
		feedback.assignment_id: feedback
		for feedback in CompletionFeedback.objects.filter(assignment__in=completed_assignments)
	}
	feedback_rows = [
		{
			'assignment': assignment,
			'form': CompletionFeedbackForm(instance=feedback_by_assignment.get(assignment.pk)),
		}
		for assignment in completed_assignments
	]
	return render(request, 'tasks/allocation_review.html', {
		'task': task,
		'run': run,
		'recommendations': run.recommendations.select_related('intern__user').all() if run else [],
		'active_assignments': active_assignments,
		'feedback_rows': feedback_rows,
	})


@login_required
@require_POST
def recommendation_approve(request, recommendation_id):
	recommendation = get_object_or_404(
		CandidateRecommendation.objects.select_related('allocation_run__task'),
		pk=recommendation_id,
	)
	task = recommendation.allocation_run.task
	_require_task_lead(request.user, task)
	reason = request.POST.get('override_reason', '')
	try:
		assignment = approve_recommendation(recommendation.pk, approved_by=request.user, override_reason=reason)
	except ValidationError as error:
		messages.error(request, error.messages[0])
		return redirect('task-allocation', task_id=task.pk)
	Notification.objects.create(
		recipient=assignment.intern.user,
		notification_type=Notification.Type.OFFER,
		title='You have a new task offer',
		message=f'You have 48 hours to respond to “{assignment.task.title}”.',
	)
	if assignment.task.reassignment_of_id:
		previous_assignment = assignment.task.reassignment_of
		Notification.objects.create(
			recipient=previous_assignment.intern.user,
			notification_type=Notification.Type.ASSIGNMENT,
			title='A new intern was offered the remaining work',
			message=f'{assignment.intern.user.get_full_name() or assignment.intern.user.email} received the remaining work on “{assignment.task.title.removeprefix("Remaining work: ")}”.',
		)
		ActivityLog.objects.create(
			actor=request.user,
			action='assignment.replacement_offer_created',
			entity_type='TaskAssignment',
			entity_id=str(assignment.pk),
			metadata={'reassigned_from': str(previous_assignment.pk)},
		)
	ActivityLog.objects.create(
		actor=request.user,
		action='assignment.offer_created',
		entity_type='TaskAssignment',
		entity_id=str(assignment.pk),
		metadata={'task_id': str(task.pk), 'intern_id': str(assignment.intern_id)},
	)
	messages.success(request, 'Offer sent. The intern has 48 hours to respond.')
	return redirect('task-allocation', task_id=task.pk)


@login_required
@require_POST
def recommendation_reject(request, recommendation_id):
	recommendation = get_object_or_404(
		CandidateRecommendation.objects.select_related('allocation_run__task'),
		pk=recommendation_id,
	)
	task = recommendation.allocation_run.task
	_require_task_lead(request.user, task)
	try:
		reject_recommendation(recommendation.pk, rejected_by=request.user)
	except ValidationError as error:
		messages.error(request, error.messages[0])
	else:
		ActivityLog.objects.create(
			actor=request.user,
			action='recommendation.rejected',
			entity_type='CandidateRecommendation',
			entity_id=str(recommendation.pk),
			metadata={'task_id': str(task.pk)},
		)
		messages.success(request, 'Recommendation rejected.')
	return redirect('task-allocation', task_id=task.pk)
