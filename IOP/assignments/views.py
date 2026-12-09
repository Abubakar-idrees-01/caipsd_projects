from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.models import ActivityLog
from notifications.models import Notification
from teams.models import TeamMembership

from .forms import CompletionFeedbackForm
from .models import CompletionFeedback, TaskAssignment
from .services import post_progress, reassign_accepted_work, respond_to_offer
from allocation.models import AllocationRun


@login_required
def my_assignments(request):
	assignments = TaskAssignment.objects.filter(intern__user=request.user).select_related(
		'task__team', 'approved_by',
	).prefetch_related('progress_updates')
	notifications = request.user.notifications.filter(read_at__isnull=True)[:5]
	return render(request, 'assignments/my_assignments.html', {
		'assignments': assignments,
		'notifications': notifications,
	})


@login_required
@require_POST
def offer_response(request, assignment_id):
	assignment = get_object_or_404(TaskAssignment, pk=assignment_id, intern__user=request.user)
	action = request.POST.get('action')
	if action not in {'accept', 'decline'}:
		messages.error(request, 'Choose accept or decline for this offer.')
		return redirect('my-assignments')
	try:
		respond_to_offer(assignment.pk, user=request.user, accept=action == 'accept')
	except ValidationError as error:
		messages.error(request, error.messages[0])
	else:
		messages.success(request, 'Offer accepted.' if action == 'accept' else 'Offer declined.')
	return redirect('my-assignments')


@login_required
@require_POST
def progress_update(request, assignment_id):
	assignment = get_object_or_404(TaskAssignment, pk=assignment_id, intern__user=request.user)
	try:
		progress = int(request.POST.get('progress_percentage', ''))
		hours = Decimal(request.POST.get('hours_spent', '0'))
	except (ValueError, InvalidOperation):
		messages.error(request, 'Enter a whole-number progress percentage and valid hours.')
		return redirect('my-assignments')
	try:
		post_progress(
			assignment.pk,
			user=request.user,
			progress_percentage=progress,
			hours_spent=hours,
			comment=request.POST.get('comment', ''),
		)
	except ValidationError as error:
		messages.error(request, error.messages[0])
	else:
		messages.success(request, 'Progress saved.')
	return redirect('my-assignments')


@login_required
def notification_inbox(request):
	notifications = request.user.notifications.all()[:100]
	return render(request, 'notifications/inbox.html', {
		'notifications': notifications,
		'unread_count': request.user.notifications.filter(read_at__isnull=True).count(),
	})


@login_required
@require_POST
def mark_notification_read(request, notification_id):
	notification = get_object_or_404(Notification, pk=notification_id, recipient=request.user)
	if notification.read_at is None:
		from django.utils import timezone

		notification.read_at = timezone.now()
		notification.save(update_fields=('read_at',))
		ActivityLog.objects.create(
			actor=request.user,
			action='notification.read',
			entity_type='Notification',
			entity_id=str(notification.pk),
		)
	return redirect('notification-inbox')


@login_required
@require_POST
def completion_feedback(request, assignment_id):
	assignment = get_object_or_404(
		TaskAssignment.objects.filter(
			pk=assignment_id,
			status=TaskAssignment.Status.COMPLETED,
			task__team__is_active=True,
			task__team__memberships__user=request.user,
			task__team__memberships__role=TeamMembership.Role.LEAD,
			task__team__memberships__is_active=True,
		).distinct(),
	)
	with transaction.atomic():
		assignment = TaskAssignment.objects.select_for_update().get(pk=assignment.pk)
		if assignment.status != TaskAssignment.Status.COMPLETED:
			messages.error(request, 'Feedback can only be recorded after an assignment is completed.')
			return redirect('task-allocation', task_id=assignment.task_id)
		feedback_instance = CompletionFeedback.objects.filter(assignment=assignment).first()
		form = CompletionFeedbackForm(request.POST, instance=feedback_instance)
		if not form.is_valid():
			errors = '; '.join(
				f'{field}: {", ".join(error_list)}'
				for field, error_list in form.errors.items()
			)
			messages.error(request, errors or 'Please review the feedback form.')
			return redirect('task-allocation', task_id=assignment.task_id)
		feedback = form.save(commit=False)
		feedback.assignment = assignment
		feedback.rated_by = request.user
		feedback.save()
		ActivityLog.objects.create(
			actor=request.user,
			action='assignment.completion_feedback_saved',
			entity_type='CompletionFeedback',
			entity_id=str(feedback.pk),
			metadata={
				'assignment_id': str(assignment.pk),
				'rating': feedback.rating,
				'on_time': feedback.on_time,
				'suggested_proficiency_change': feedback.suggested_proficiency_change,
			},
		)
		Notification.objects.create(
			recipient=assignment.intern.user,
			notification_type=Notification.Type.ASSIGNMENT,
			title='Your work received team feedback',
			message=f'Your team lead rated “{assignment.task.title}” {feedback.rating} out of 5.',
		)
	messages.success(request, 'Completion feedback saved. It will inform future recommendation reliability scores.')
	return redirect('task-allocation', task_id=assignment.task_id)


@login_required
@require_POST
def reassign_work(request, assignment_id):
	reason = request.POST.get('reason', '')
	try:
		replacement_task, run = reassign_accepted_work(
			assignment_id,
			lead=request.user,
			reason=reason,
		)
	except ValidationError as error:
		messages.error(request, error.messages[0])
		return redirect('task-list')
	messages.success(
		request,
		'Remaining work has no feasible candidates yet; review constraints or adjust availability.'
		if run.status == AllocationRun.Status.NO_FEASIBLE
		else 'Remaining work was reassessed. Review the new recommendations before sending another offer.',
	)
	return redirect('task-allocation', task_id=replacement_task.pk)
