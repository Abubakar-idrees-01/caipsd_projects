from dataclasses import dataclass
from datetime import date, datetime, timedelta
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.core.exceptions import PermissionDenied, ValidationError
from django.db import transaction
from django.db.models import Avg, Count, Q
from django.utils import timezone

from assignments.models import AssignmentSession, AssignmentWeeklyHours, CompletionFeedback, TaskAssignment
from availability.services import get_availability_windows, get_remaining_capacity_hours
from interns.models import InternProfile
from teams.models import TeamMembership

from .models import AllocationRun, CandidateRecommendation


ALGORITHM_VERSION = 'mvp-1'
SCORE_WEIGHTS = {
    'skill_match': 30,
    'availability_fit': 25,
    'capacity_fit': 15,
    'reliability': 10,
    'fairness': 10,
    'training_growth': 10,
}
ACTIVE_ASSIGNMENT_STATUSES = (
    TaskAssignment.Status.OFFERED,
    TaskAssignment.Status.ACCEPTED,
    TaskAssignment.Status.IN_PROGRESS,
    TaskAssignment.Status.COMPLETED,
)


@dataclass(frozen=True)
class CandidateEvaluation:
    eligible: bool
    score: Decimal
    breakdown: dict
    reasons: list[str]
    explanation: str
    weekly_plan: list[dict]


def _monday(day: date) -> date:
    return day - timedelta(days=day.weekday())


def _task_weeks(task, profile) -> list[date]:
    local_tz = ZoneInfo(profile.timezone)
    start_at = task.start_at or timezone.now()
    start_day = start_at.astimezone(local_tz).date()
    end_day = task.deadline.astimezone(local_tz).date()
    first_week = _monday(start_day)
    last_week = _monday(end_day)
    weeks = []
    current = first_week
    while current <= last_week:
        weeks.append(current)
        current += timedelta(days=7)
    return weeks


def _task_windows(task, profile, week_start):
    """Clip a week's recurring availability to the task's actual start and deadline."""
    local_tz = ZoneInfo(profile.timezone)
    start_at = task.start_at or timezone.now()
    week_end = week_start + timedelta(days=7)
    week_start_at = datetime.combine(week_start, datetime.min.time(), tzinfo=local_tz).astimezone(timezone.get_current_timezone())
    week_end_at = datetime.combine(week_end, datetime.min.time(), tzinfo=local_tz).astimezone(timezone.get_current_timezone())
    window_start = max(start_at, week_start_at)
    window_end = min(task.deadline, week_end_at)
    if window_start >= window_end:
        return []
    clipped = []
    for window in get_availability_windows(profile, week_start):
        start = max(window.start_at, window_start)
        end = min(window.end_at, window_end)
        if start < end:
            clipped.append(type(window)(start, end))
    return clipped


def _skill_factor(task, profile) -> tuple[Decimal, list[str]]:
    requirements = list(task.skill_requirements.select_related('skill'))
    if not requirements:
        return Decimal('100'), []

    intern_skills = {
        item.skill_id: item
        for item in profile.skills.select_related('skill').filter(skill__is_active=True)
    }
    factors = []
    reasons = []
    for requirement in requirements:
        match = intern_skills.get(requirement.skill_id)
        if match is None or match.proficiency < requirement.minimum_proficiency:
            if requirement.is_mandatory:
                reasons.append(f"Missing required skill: {requirement.skill.name} at level {requirement.minimum_proficiency} or higher.")
            factors.append(Decimal('0'))
            continue
        if requirement.require_verified and match.verification_status != match.VerificationStatus.VERIFIED:
            if requirement.is_mandatory:
                reasons.append(f"{requirement.skill.name} must be lead-verified.")
            factors.append(Decimal('0'))
            continue
        verification_multiplier = Decimal('1') if match.verification_status == match.VerificationStatus.VERIFIED else Decimal('0.8')
        factors.append((Decimal(match.proficiency) / Decimal('5')) * Decimal('100') * verification_multiplier)
    return sum(factors, Decimal('0')) / Decimal(len(factors)), reasons


def _fixed_slots_feasible(task, profile, windows) -> list[str]:
    reasons = []
    slots = list(task.time_slots.filter(required=True))
    if not slots:
        return ['Fixed task has no required time slots.']
    for slot in slots:
        if not any(window.start_at <= slot.start_at and window.end_at >= slot.end_at for window in windows):
            reasons.append(f'Required time slot {slot.start_at:%a %H:%M}–{slot.end_at:%H:%M} is outside availability.')
            continue
        conflict = AssignmentSession.objects.filter(
            assignment__intern=profile,
            start_at__lt=slot.end_at,
            end_at__gt=slot.start_at,
        ).filter(
            Q(assignment__status__in=(TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS,
                                      TaskAssignment.Status.COMPLETED))
            | Q(assignment__status=TaskAssignment.Status.OFFERED, assignment__offer_expires_at__gt=timezone.now())
        ).exists()
        if conflict:
            reasons.append(f'Required time slot {slot.start_at:%a %H:%M} overlaps an existing assignment.')
    return reasons


def _reliability_factor(profile) -> Decimal:
    completed_count = TaskAssignment.objects.filter(
        intern=profile,
        status=TaskAssignment.Status.COMPLETED,
    ).count()
    if completed_count < 3:
        return Decimal('50')
    feedback = CompletionFeedback.objects.filter(assignment__intern=profile).aggregate(
        on_time_rate=Avg('on_time'),
        average_rating=Avg('rating'),
    )
    if feedback['on_time_rate'] is None:
        return Decimal('50')
    punctuality = Decimal(str(feedback['on_time_rate'])) * Decimal('100')
    rating = Decimal(str(feedback['average_rating'] or 0)) * Decimal('20')
    return (punctuality + rating) / Decimal('2')


def _fairness_factor(profile) -> Decimal:
    since = timezone.now() - timedelta(days=28)
    recent_count = TaskAssignment.objects.filter(
        intern=profile,
        assigned_at__gte=since,
        status__in=ACTIVE_ASSIGNMENT_STATUSES,
    ).count()
    return max(Decimal('0'), Decimal('100') - Decimal(recent_count * 15))


def evaluate_candidate(task, profile: InternProfile) -> CandidateEvaluation:
    """Evaluate one intern against hard constraints before calculating a ranking score."""
    reasons = []
    if not profile.user.is_active:
        reasons.append('Intern account is inactive.')
    is_member = TeamMembership.objects.filter(
        user=profile.user,
        team=task.team,
        role=TeamMembership.Role.INTERN,
        is_active=True,
    ).exists()
    if not is_member:
        reasons.append('Intern is not an active member of this task team.')
    if not profile.availability_slots.filter(is_active=True).exists():
        reasons.append('Availability is incomplete; add recurring weekly slots first.')
    if profile.default_weekly_capacity <= 0:
        reasons.append('Weekly capacity must be greater than zero.')

    skill_score, skill_reasons = _skill_factor(task, profile)
    reasons.extend(skill_reasons)
    weeks = _task_weeks(task, profile)
    min_session_hours = Decimal(task.min_session_minutes) / Decimal('60')
    weekly_plan = []
    total_available = Decimal('0')
    total_capacity = Decimal('0')
    fixed_hours_by_week = {}

    if task.scheduling_type == task.SchedulingType.FIXED:
        required_slots = list(task.time_slots.filter(required=True))
        all_windows = [window for week in weeks for window in _task_windows(task, profile, week)]
        reasons.extend(_fixed_slots_feasible(task, profile, all_windows))
        local_tz = ZoneInfo(profile.timezone)
        for slot in required_slots:
            slot_week = _monday(slot.start_at.astimezone(local_tz).date())
            fixed_hours_by_week[slot_week] = fixed_hours_by_week.get(slot_week, Decimal('0')) + Decimal(
                str((slot.end_at - slot.start_at).total_seconds()),
            ) / Decimal('3600')
        if sum(fixed_hours_by_week.values(), Decimal('0')) < Decimal(task.hours_per_intern):
            reasons.append('Required fixed time slots provide fewer hours than the task effort.')

    remaining_hours = Decimal(task.hours_per_intern)
    continuous_plan = None
    for week_start in weeks:
        capacity_hours = get_remaining_capacity_hours(profile, week_start)
        if task.scheduling_type == task.SchedulingType.FIXED:
            scheduled_fixed_hours = min(remaining_hours, fixed_hours_by_week.get(week_start, Decimal('0')))
            available_hours = min(scheduled_fixed_hours, capacity_hours)
            window_hours = scheduled_fixed_hours
        else:
            windows = _task_windows(task, profile, week_start)
            windows = [window for window in windows if window.duration_hours >= min_session_hours]
            window_hours = sum((window.duration_hours for window in windows), Decimal('0'))
            available_hours = min(window_hours, capacity_hours)
        total_available += available_hours
        total_capacity += capacity_hours

        if task.needs_continuous_block and task.scheduling_type == task.SchedulingType.FLEXIBLE:
            windows = _task_windows(task, profile, week_start)
            windows = [window for window in windows if window.duration_hours >= min_session_hours]
            max_window = max((window.duration_hours for window in windows), default=Decimal('0'))
            if max_window >= remaining_hours and capacity_hours >= remaining_hours:
                continuous_plan = [{'week_start': week_start.isoformat(), 'hours': str(remaining_hours)}]
                break
        elif remaining_hours > 0 and available_hours > 0:
            scheduled = min(remaining_hours, available_hours)
            weekly_plan.append({'week_start': week_start.isoformat(), 'hours': str(scheduled.quantize(Decimal('0.01')))})
            remaining_hours -= scheduled

    if task.needs_continuous_block and task.scheduling_type == task.SchedulingType.FLEXIBLE:
        if continuous_plan is None:
            reasons.append('No single available block can fit the full task effort and weekly capacity.')
            weekly_plan = []
        else:
            weekly_plan = continuous_plan
            remaining_hours = Decimal('0')

    if remaining_hours > 0:
        reasons.append(
            f'Insufficient usable time or capacity: {task.hours_per_intern}h required, '
            f'{(Decimal(task.hours_per_intern) - remaining_hours):.2f}h can be planned.'
        )

    required_hours = Decimal(task.hours_per_intern)
    availability_score = min(Decimal('100'), (total_available / required_hours * Decimal('100'))) if required_hours else Decimal('0')
    capacity_score = min(Decimal('100'), (total_capacity / required_hours * Decimal('100'))) if required_hours else Decimal('0')
    reliability_score = _reliability_factor(profile)
    fairness_score = _fairness_factor(profile)
    training_score = {
        InternProfile.ExperienceLevel.BEGINNER: Decimal('100'),
        InternProfile.ExperienceLevel.INTERMEDIATE: Decimal('65'),
        InternProfile.ExperienceLevel.ADVANCED: Decimal('30'),
    }[profile.experience_level] if task.is_training else Decimal('50')
    breakdown = {
        'skill_match': round(float(skill_score), 2),
        'availability_fit': round(float(availability_score), 2),
        'capacity_fit': round(float(capacity_score), 2),
        'reliability': round(float(reliability_score), 2),
        'fairness': round(float(fairness_score), 2),
        'training_growth': round(float(training_score), 2),
    }
    weighted_score = sum(
        (Decimal(str(breakdown[key])) * Decimal(weight) for key, weight in SCORE_WEIGHTS.items()),
        Decimal('0'),
    ) / Decimal('100')
    eligible = not reasons
    if not reasons:
        explanation = 'Meets the required skills, schedule, and capacity constraints.'
    else:
        explanation = 'Not eligible: ' + ' '.join(reasons)
    return CandidateEvaluation(
        eligible=eligible,
        score=weighted_score.quantize(Decimal('0.01')),
        breakdown=breakdown,
        reasons=reasons,
        explanation=explanation,
        weekly_plan=weekly_plan if eligible else [],
    )


def _is_team_lead(user, team) -> bool:
    return TeamMembership.objects.filter(
        user=user,
        team=team,
        role=TeamMembership.Role.LEAD,
        is_active=True,
    ).exists()


def run_allocation(task, *, initiated_by) -> AllocationRun:
    """Persist ranked candidate results for one open task; do not make assignments."""
    if not _is_team_lead(initiated_by, task.team):
        raise PermissionDenied('Only an active lead for this team can run allocation.')
    if task.status != task.Status.OPEN:
        raise ValidationError('Only open tasks can be allocated.')
    if task.deadline <= timezone.now():
        raise ValidationError('Task deadline must be in the future.')

    with transaction.atomic():
        run = AllocationRun.objects.create(
            task=task,
            initiated_by=initiated_by,
            algorithm_version=ALGORITHM_VERSION,
            weights_snapshot=SCORE_WEIGHTS,
            input_snapshot={
                'task_id': str(task.pk),
                'title': task.title,
                'hours_per_intern': str(task.hours_per_intern),
                'required_interns': task.required_interns,
                'deadline': task.deadline.isoformat(),
                'min_session_minutes': task.min_session_minutes,
                'scheduling_type': task.scheduling_type,
                'priority': task.priority,
            },
        )
        candidates = InternProfile.objects.filter(
            user__is_active=True,
            user__memberships__team=task.team,
            user__memberships__role=TeamMembership.Role.INTERN,
            user__memberships__is_active=True,
        ).select_related('user').distinct()
        if task.reassignment_of_id:
            candidates = candidates.exclude(pk=task.reassignment_of.intern_id)
        rows = []
        for profile in candidates:
            result = evaluate_candidate(task, profile)
            rows.append(CandidateRecommendation(
                allocation_run=run,
                intern=profile,
                eligible=result.eligible,
                match_score=result.score,
                score_breakdown=result.breakdown,
                exclusion_reasons=result.reasons,
                explanation=result.explanation,
                weekly_plan=result.weekly_plan,
            ))
        CandidateRecommendation.objects.bulk_create(rows)
        if not any(row.eligible for row in rows):
            run.status = AllocationRun.Status.NO_FEASIBLE
            run.save(update_fields=('status',))
        return run


def approve_recommendation(recommendation_id, *, approved_by, override_reason: str = '') -> TaskAssignment:
    """Revalidate and reserve candidate capacity under locks before issuing an offer."""
    with transaction.atomic():
        recommendation = CandidateRecommendation.objects.select_for_update().select_related(
            'allocation_run__task', 'intern__user',
        ).get(pk=recommendation_id)
        task = type(recommendation.allocation_run.task).objects.select_for_update().get(
            pk=recommendation.allocation_run.task_id,
        )
        if not _is_team_lead(approved_by, task.team):
            raise PermissionDenied('Only an active lead for this team can approve recommendations.')
        if task.status not in (task.Status.OPEN, task.Status.ASSIGNED):
            raise ValidationError('This task is not accepting assignments.')
        if not recommendation.eligible or recommendation.decision != CandidateRecommendation.Decision.PENDING:
            raise ValidationError('Only pending, eligible recommendations can be approved.')
        profile = InternProfile.objects.select_for_update().get(pk=recommendation.intern_id)
        revalidated = evaluate_candidate(task, profile)
        if not revalidated.eligible:
            raise ValidationError('Candidate is no longer feasible: ' + ' '.join(revalidated.reasons))
        if TaskAssignment.objects.filter(
            task=task,
            intern=profile,
            status__in=ACTIVE_ASSIGNMENT_STATUSES,
        ).exists():
            raise ValidationError('This intern already has an active assignment for the task.')
        active_count = task.assignments.filter(status__in=ACTIVE_ASSIGNMENT_STATUSES).count()
        if active_count >= task.required_interns:
            raise ValidationError('The task already has all required interns; partial fill has reached its limit.')

        top_candidate = recommendation.allocation_run.recommendations.filter(
            eligible=True,
        ).order_by('-match_score', 'intern__user__last_name', 'intern__user__first_name').first()
        is_override = top_candidate is not None and top_candidate.pk != recommendation.pk
        if is_override and not override_reason.strip():
            raise ValidationError('A reason is required when approving someone other than the top recommendation.')

        assignment = TaskAssignment.objects.create(
            task=task,
            intern=profile,
            recommendation=recommendation,
            allocated_hours=task.hours_per_intern,
            approved_by=approved_by,
            offer_expires_at=timezone.now() + timedelta(hours=48),
            override_reason=override_reason.strip() if is_override else '',
        )
        if task.reassignment_of_id:
            previous_assignment = TaskAssignment.objects.select_for_update().get(pk=task.reassignment_of_id)
            if previous_assignment.replaced_by_id:
                raise ValidationError('A replacement assignment already exists for this work.')
            if previous_assignment.status != TaskAssignment.Status.CANCELLED:
                raise ValidationError('The original assignment is not closed for reassignment.')
            previous_assignment.replaced_by = assignment
            previous_assignment.save(update_fields=('replaced_by',))
        plan = revalidated.weekly_plan
        for week in plan:
            AssignmentWeeklyHours.objects.create(
                assignment=assignment,
                week_start=date.fromisoformat(week['week_start']),
                hours=Decimal(week['hours']),
            )
        if task.scheduling_type == task.SchedulingType.FIXED:
            AssignmentSession.objects.bulk_create([
                AssignmentSession(
                    assignment=assignment,
                    start_at=slot.start_at,
                    end_at=slot.end_at,
                )
                for slot in task.time_slots.filter(required=True)
            ])
        recommendation.decision = (
            CandidateRecommendation.Decision.OVERRIDDEN
            if is_override
            else CandidateRecommendation.Decision.APPROVED
        )
        recommendation.save(update_fields=('decision',))
        if active_count + 1 >= task.required_interns:
            task.status = task.Status.ASSIGNED
            task.save(update_fields=('status', 'updated_at'))
        return assignment


def reject_recommendation(recommendation_id, *, rejected_by) -> CandidateRecommendation:
    with transaction.atomic():
        recommendation = CandidateRecommendation.objects.select_for_update().select_related(
            'allocation_run__task',
        ).get(pk=recommendation_id)
        if not _is_team_lead(rejected_by, recommendation.allocation_run.task.team):
            raise PermissionDenied('Only an active lead for this team can reject recommendations.')
        if recommendation.decision != CandidateRecommendation.Decision.PENDING:
            raise ValidationError('This recommendation already has a decision.')
        recommendation.decision = CandidateRecommendation.Decision.REJECTED
        recommendation.save(update_fields=('decision',))
        return recommendation
