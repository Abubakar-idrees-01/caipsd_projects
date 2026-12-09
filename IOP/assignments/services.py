from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from allocation.engine import run_allocation
from allocation.models import AllocationRun
from audit.models import ActivityLog
from notifications.models import Notification
from tasks.models import Task, TaskSkillRequirement, TaskTimeSlot
from teams.models import TeamMembership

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


def reassign_accepted_work(assignment_id, *, lead, reason: str) -> tuple[Task, AllocationRun]:
    """Close accepted work and create a scored task for its uncompleted effort."""
    reason = reason.strip()
    if not reason:
        raise ValidationError('A reason is required before accepted work can be reassigned.')

    with transaction.atomic():
        assignment = TaskAssignment.objects.select_for_update().select_related(
            'task__team', 'intern__user',
        ).get(pk=assignment_id)
        if not TeamMembership.objects.filter(
            user=lead,
            team=assignment.task.team,
            role=TeamMembership.Role.LEAD,
            is_active=True,
            team__is_active=True,
        ).exists():
            raise PermissionDenied('Only an active lead for this task team can reassign work.')
        if assignment.status not in (TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS):
            raise ValidationError('Only accepted or in-progress assignments can be reassigned here.')
        logged_hours = assignment.progress_updates.aggregate(total=Sum('hours_spent'))['total'] or Decimal('0')
        remaining_hours = Decimal(assignment.allocated_hours) - Decimal(logged_hours)
        if remaining_hours <= 0:
            raise ValidationError('There are no uncompleted hours left to reassign.')
        if assignment.task.deadline <= timezone.now():
            raise ValidationError('The task deadline has passed; extend the deadline before reassigning work.')
        now = timezone.now()
        future_fixed_slots = []
        if assignment.task.scheduling_type == Task.SchedulingType.FIXED:
            future_fixed_slots = list(assignment.task.time_slots.filter(
                required=True,
                start_at__gte=now,
                end_at__lte=assignment.task.deadline,
            ).order_by('start_at'))
            for previous_slot, next_slot in zip(future_fixed_slots, future_fixed_slots[1:]):
                if next_slot.start_at < previous_slot.end_at:
                    raise ValidationError('The remaining fixed sessions overlap; correct the schedule before reassignment.')
            future_hours = sum(
                (Decimal(str((slot.end_at - slot.start_at).total_seconds())) / Decimal('3600') for slot in future_fixed_slots),
                Decimal('0'),
            )
            if future_hours < remaining_hours:
                raise ValidationError('Not enough future fixed sessions remain for the uncompleted work. Reschedule the task before reassigning it.')

        source_task = assignment.task
        replacement_task = Task.objects.create(
            team=source_task.team,
            created_by=lead,
            reassignment_of=assignment,
            title=f'Remaining work: {source_task.title}'[:180],
            description=f'{source_task.description}\n\nReassignment handover: {reason}',
            priority=source_task.priority,
            scheduling_type=source_task.scheduling_type,
            start_at=now,
            deadline=source_task.deadline,
            required_interns=1,
            hours_per_intern=remaining_hours,
            min_session_minutes=source_task.min_session_minutes,
            needs_continuous_block=source_task.needs_continuous_block,
            is_training=source_task.is_training,
            status=Task.Status.OPEN,
        )
        TaskSkillRequirement.objects.bulk_create([
            TaskSkillRequirement(
                task=replacement_task,
                skill=requirement.skill,
                minimum_proficiency=requirement.minimum_proficiency,
                is_mandatory=requirement.is_mandatory,
                require_verified=requirement.require_verified,
            )
            for requirement in source_task.skill_requirements.select_related('skill').all()
        ])
        if future_fixed_slots:
            TaskTimeSlot.objects.bulk_create([
                TaskTimeSlot(
                    task=replacement_task,
                    start_at=slot.start_at,
                    end_at=slot.end_at,
                    required=True,
                )
                for slot in future_fixed_slots
            ])

        assignment.status = TaskAssignment.Status.CANCELLED
        assignment.closed_reason = f'Reassigned by {lead.get_full_name() or lead.email}: {reason}'
        assignment.save(update_fields=('status', 'closed_reason'))
        other_active_assignments = source_task.assignments.filter(
            status__in=(
                TaskAssignment.Status.OFFERED,
                TaskAssignment.Status.ACCEPTED,
                TaskAssignment.Status.IN_PROGRESS,
            ),
        ).exclude(pk=assignment.pk).exists()
        if not other_active_assignments and source_task.status != Task.Status.CANCELLED:
            source_task.status = Task.Status.CANCELLED
            source_task.save(update_fields=('status', 'updated_at'))
        run = run_allocation(replacement_task, initiated_by=lead)
        ActivityLog.objects.create(
            actor=lead,
            action='assignment.accepted_work_reassigned',
            entity_type='TaskAssignment',
            entity_id=str(assignment.pk),
            metadata={
                'replacement_task_id': str(replacement_task.pk),
                'allocation_run_id': str(run.pk),
                'reason': reason,
                'logged_hours': str(logged_hours),
                'remaining_hours': str(remaining_hours),
            },
        )
        Notification.objects.create(
            recipient=assignment.intern.user,
            notification_type=Notification.Type.ASSIGNMENT,
            title='Your assignment was reassigned',
            message=f'“{source_task.title}” was reassigned. Your {logged_hours} logged hour(s) remain recorded. Reason: {reason}',
        )
        Notification.objects.create(
            recipient=lead,
            notification_type=Notification.Type.ASSIGNMENT,
            title='Remaining work is ready for allocation',
            message=f'{remaining_hours} hour(s) of “{source_task.title}” are ready for a new recommendation run.',
        )
        return replacement_task, run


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
