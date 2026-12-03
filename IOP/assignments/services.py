from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from audit.models import ActivityLog
from notifications.models import Notification

from .models import TaskAssignment, TaskProgressUpdate


class OfferExpired(ValidationError):
    """Raised after an expired offer is persisted as expired."""


def respond_to_offer(assignment_id, *, user, accept: bool) -> TaskAssignment:
    """Accept or decline an intern's own offer with state and expiry checks."""
    expired = False
    with transaction.atomic():
        assignment = TaskAssignment.objects.select_for_update().select_related('intern').get(pk=assignment_id)
        if assignment.intern.user_id != user.pk:
            raise PermissionDenied('You can only respond to your own assignment offers.')
        if assignment.status != TaskAssignment.Status.OFFERED:
            raise ValidationError('This offer is no longer awaiting a response.')
        if assignment.offer_expires_at <= timezone.now():
            assignment.status = TaskAssignment.Status.EXPIRED
            assignment.closed_reason = 'Offer expired before the intern responded.'
            assignment.save(update_fields=('status', 'closed_reason'))
            ActivityLog.objects.create(
                actor=user,
                action='offer.expired_by_response',
                entity_type='TaskAssignment',
                entity_id=str(assignment.pk),
            )
            if assignment.task.status == assignment.task.Status.ASSIGNED:
                assignment.task.status = assignment.task.Status.OPEN
                assignment.task.save(update_fields=('status', 'updated_at'))
            Notification.objects.create(
                recipient=assignment.approved_by,
                notification_type=Notification.Type.ASSIGNMENT,
                title='An assignment offer expired',
                message=f'The offer to {user.get_full_name() or user.email} for “{assignment.task.title}” expired.',
            )
            expired = True
        else:
            assignment.status = TaskAssignment.Status.ACCEPTED if accept else TaskAssignment.Status.DECLINED
            if not accept:
                assignment.closed_reason = 'Intern declined the offer.'
            assignment.save(update_fields=('status', 'closed_reason'))
            ActivityLog.objects.create(
                actor=user,
                action='offer.accepted' if accept else 'offer.declined',
                entity_type='TaskAssignment',
                entity_id=str(assignment.pk),
                metadata={'task_id': str(assignment.task_id)},
            )
            if not accept:
                if assignment.task.status == assignment.task.Status.ASSIGNED:
                    assignment.task.status = assignment.task.Status.OPEN
                    assignment.task.save(update_fields=('status', 'updated_at'))
                Notification.objects.create(
                    recipient=assignment.approved_by,
                    notification_type=Notification.Type.ASSIGNMENT,
                    title='An assignment offer was declined',
                    message=f'{user.get_full_name() or user.email} declined “{assignment.task.title}”.',
                )
    if expired:
        raise OfferExpired('This offer has expired.')
    return assignment


def post_progress(assignment_id, *, user, progress_percentage: int, hours_spent: Decimal, comment: str = ''):
    """Record an intern progress update and advance assignment state safely."""
    with transaction.atomic():
        assignment = TaskAssignment.objects.select_for_update().select_related('intern').get(pk=assignment_id)
        if assignment.intern.user_id != user.pk:
            raise PermissionDenied('You can only update your own assignments.')
        if assignment.status not in (TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS):
            raise ValidationError('Progress can only be posted for accepted or in-progress assignments.')
        if not 0 <= progress_percentage <= 100:
            raise ValidationError('Progress must be between 0 and 100.')
        if hours_spent < 0:
            raise ValidationError('Hours spent cannot be negative.')

        prior_progress = assignment.progress_updates.order_by('-created_at', '-pk').values_list(
            'progress_percentage', flat=True,
        ).first()
        if prior_progress is not None and progress_percentage < prior_progress:
            raise ValidationError('Progress cannot move backwards.')
        total_hours = assignment.progress_updates.aggregate(total=Sum('hours_spent'))['total'] or Decimal('0')
        if total_hours + hours_spent > assignment.allocated_hours:
            raise ValidationError('Reported hours exceed the allocated task hours.')

        update = TaskProgressUpdate.objects.create(
            assignment=assignment,
            updated_by=user,
            progress_percentage=progress_percentage,
            hours_spent=hours_spent,
            comment=comment.strip(),
        )
        assignment.status = (
            TaskAssignment.Status.COMPLETED
            if progress_percentage == 100
            else TaskAssignment.Status.IN_PROGRESS
        )
        fields = ['status']
        if progress_percentage == 100:
            assignment.completed_at = timezone.now()
            fields.append('completed_at')
        assignment.save(update_fields=fields)
        ActivityLog.objects.create(
            actor=user,
            action='assignment.progress_posted',
            entity_type='TaskAssignment',
            entity_id=str(assignment.pk),
            metadata={'progress_percentage': progress_percentage, 'hours_spent': str(hours_spent)},
        )
        Notification.objects.create(
            recipient=assignment.approved_by,
            notification_type=Notification.Type.ASSIGNMENT,
            title='Intern shared assignment progress',
            message=f'{user.get_full_name() or user.email} updated “{assignment.task.title}” to {progress_percentage}%.',
        )
        return update


def expire_offers(*, now=None) -> int:
    """Expire outstanding offers that passed their 48-hour decision window."""
    now = now or timezone.now()
    due_offers = TaskAssignment.objects.filter(
        status=TaskAssignment.Status.OFFERED,
        offer_expires_at__lte=now,
    ).select_related('intern__user', 'approved_by', 'task')
    expired_count = 0
    for assignment in due_offers.iterator():
        updated = TaskAssignment.objects.filter(pk=assignment.pk, status=TaskAssignment.Status.OFFERED).update(
            status=TaskAssignment.Status.EXPIRED,
            closed_reason='Offer expired without a response.',
        )
        if not updated:
            continue
        if assignment.task.status == assignment.task.Status.ASSIGNED:
            assignment.task.status = assignment.task.Status.OPEN
            assignment.task.save(update_fields=('status', 'updated_at'))
        ActivityLog.objects.create(
            actor=None,
            action='offer.expired',
            entity_type='TaskAssignment',
            entity_id=str(assignment.pk),
            metadata={'task_id': str(assignment.task_id)},
        )
        Notification.objects.create(
            recipient=assignment.approved_by,
            notification_type=Notification.Type.ASSIGNMENT,
            title='An assignment offer expired',
            message=f'The offer to {assignment.intern.user.get_full_name() or assignment.intern.user.email} for “{assignment.task.title}” expired.',
        )
        expired_count += 1
    return expired_count
