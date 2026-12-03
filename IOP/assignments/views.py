from decimal import Decimal, InvalidOperation

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.models import ActivityLog
from notifications.models import Notification

from .models import TaskAssignment
from .services import post_progress, respond_to_offer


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
	return redirect(request.POST.get('next') or 'my-assignments')
