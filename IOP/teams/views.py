from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST
from datetime import date, datetime, time, timedelta
from decimal import Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from accounts.models import User
from audit.models import ActivityLog
from availability.services import get_availability_windows, get_committed_hours, get_remaining_capacity_hours
from interns.models import InternProfile, Skill
from notifications.models import Notification
from assignments.models import TaskAssignment

from .forms import AddTeamInternForm
from .models import Team, TeamMembership


def _lead_team_or_404(user, team_id):
	return get_object_or_404(
		Team.objects.filter(
			pk=team_id,
			is_active=True,
			memberships__user=user,
			memberships__role=TeamMembership.Role.LEAD,
			memberships__is_active=True,
		),
	)


@login_required
def team_roster(request, team_id):
	team = _lead_team_or_404(request.user, team_id)
	if request.method == 'POST':
		form = AddTeamInternForm(request.POST, team=team)
		if form.is_valid():
			with transaction.atomic():
				intern_user = User.objects.select_for_update().get(pk=form.intern_user.pk)
				membership, created = TeamMembership.objects.update_or_create(
					user=intern_user,
					team=team,
					defaults={
						'role': TeamMembership.Role.INTERN,
						'is_active': True,
					'joined_at': timezone.now(),
						'left_at': None,
					},
				)
				InternProfile.objects.get_or_create(user=intern_user)
				ActivityLog.objects.create(
					actor=request.user,
					action='team.intern_added' if created else 'team.intern_reactivated',
					entity_type='TeamMembership',
					entity_id=str(membership.pk),
					metadata={'team_id': str(team.pk), 'intern_id': str(intern_user.pk)},
				)
				Notification.objects.create(
					recipient=intern_user,
					notification_type=Notification.Type.SYSTEM,
					title='You joined a team',
					message=f'You are now a member of {team.name}. Complete your profile and availability to receive suitable task offers.',
				)
			messages.success(request, f'{intern_user.get_full_name() or intern_user.email} was added to {team.name}.')
			return redirect('team-roster', team_id=team.pk)
		messages.error(request, 'Please correct the email address below.')
	else:
		form = AddTeamInternForm(team=team)

	memberships = team.memberships.filter(
		role=TeamMembership.Role.INTERN,
		is_active=True,
		user__is_active=True,
	).select_related('user', 'user__intern_profile').prefetch_related(
		'user__intern_profile__skills__skill',
		'user__intern_profile__availability_slots',
		'user__intern_profile__assignments',
	).order_by('user__last_name', 'user__first_name', 'user__email')
	return render(request, 'teams/roster.html', {
		'team': team,
		'memberships': memberships,
		'intern_count': memberships.count(),
		'add_form': form,
	})


@login_required
def team_reports(request, team_id):
	team = _lead_team_or_404(request.user, team_id)
	today = timezone.localdate()
	week_start = today - timedelta(days=today.weekday())
	memberships = team.memberships.filter(
		role=TeamMembership.Role.INTERN,
		is_active=True,
		user__is_active=True,
	).select_related('user', 'user__intern_profile')

	total_capacity = Decimal('0')
	total_committed = Decimal('0')
	profiles_missing_availability = 0
	for membership in memberships:
		try:
			profile = membership.user.intern_profile
		except InternProfile.DoesNotExist:
			profile = None
		if profile is None:
			total_capacity += Decimal('0')
			profiles_missing_availability += 1
			continue
		total_capacity += get_remaining_capacity_hours(profile, week_start, Decimal('0')) + get_committed_hours(profile, week_start)
		total_committed += get_committed_hours(profile, week_start)
		if not profile.availability_slots.filter(is_active=True).exists():
			profiles_missing_availability += 1

	assignments = TaskAssignment.objects.filter(task__team=team)
	workload_percent = int((total_committed / total_capacity * 100)) if total_capacity > 0 else 0
	metrics = {
		'intern_count': memberships.count(),
		'task_count': team.tasks.count(),
		'open_tasks': team.tasks.filter(status='OPEN').count(),
		'assigned_tasks': team.tasks.filter(status='ASSIGNED').count(),
		'offers': assignments.filter(status=TaskAssignment.Status.OFFERED).count(),
		'in_progress': assignments.filter(status__in=(TaskAssignment.Status.ACCEPTED, TaskAssignment.Status.IN_PROGRESS)).count(),
		'completed': assignments.filter(status=TaskAssignment.Status.COMPLETED).count(),
		'declined_or_expired': assignments.filter(status__in=(TaskAssignment.Status.DECLINED, TaskAssignment.Status.EXPIRED)).count(),
		'total_capacity': total_capacity.quantize(Decimal('0.1')),
		'total_committed': total_committed.quantize(Decimal('0.1')),
		'workload_percent': workload_percent,
		'missing_availability': profiles_missing_availability,
	}
	recent_assignments = assignments.select_related('task', 'intern__user').order_by('-assigned_at')[:20]
	return render(request, 'teams/reports.html', {
		'team': team,
		'metrics': metrics,
		'recent_assignments': recent_assignments,
		'week_start': week_start,
	})


def _week_start_from_request(request):
	today = timezone.localdate()
	default_week = today - timedelta(days=today.weekday())
	requested = request.GET.get('week', '')
	if not requested:
		return default_week
	try:
		week_start = date.fromisoformat(requested)
	except ValueError:
		messages.error(request, 'Choose a valid date for the availability week.')
		return default_week
	if week_start.weekday() != 0:
		messages.info(request, 'Availability weeks start on Monday. Showing the week containing that date.')
		week_start -= timedelta(days=week_start.weekday())
	return week_start


def _daily_available_hours(profile, week_start):
	day_totals = [Decimal('0') for _ in range(7)]
	if profile is None:
		return day_totals
	local_tz = ZoneInfo(profile.timezone)
	week_end = week_start + timedelta(days=7)
	for window in get_availability_windows(profile, week_start):
		cursor = window.start_at.astimezone(local_tz)
		end_at = window.end_at.astimezone(local_tz)
		while cursor < end_at:
			next_midnight = datetime.combine(cursor.date() + timedelta(days=1), time.min, tzinfo=local_tz)
			segment_end = min(end_at, next_midnight)
			if week_start <= cursor.date() < week_end:
				seconds = Decimal(str((segment_end - cursor).total_seconds()))
				day_totals[(cursor.date() - week_start).days] += seconds / Decimal('3600')
			cursor = segment_end
	return day_totals


@login_required
def team_availability(request, team_id):
	team = _lead_team_or_404(request.user, team_id)
	week_start = _week_start_from_request(request)
	memberships = team.memberships.filter(
		role=TeamMembership.Role.INTERN,
		is_active=True,
		user__is_active=True,
	).select_related('user', 'user__intern_profile').prefetch_related(
		'user__intern_profile__skills__skill',
	)
	team_skills = Skill.objects.filter(
		is_active=True,
		intern_skills__intern__user__memberships__team=team,
		intern_skills__intern__user__memberships__role=TeamMembership.Role.INTERN,
		intern_skills__intern__user__memberships__is_active=True,
	).distinct().order_by('category', 'name')
	selected_skill = request.GET.get('skill', '')
	if selected_skill:
		try:
			selected_skill_id = UUID(selected_skill)
		except ValueError:
			selected_skill_id = None
		if selected_skill_id and team_skills.filter(pk=selected_skill_id).exists():
			memberships = memberships.filter(user__intern_profile__skills__skill_id=selected_skill_id)
			memberships = memberships.distinct()
		else:
			messages.error(request, 'That skill is not used by an active intern on this team.')
			selected_skill = ''

	roster = []
	for membership in memberships:
		try:
			profile = membership.user.intern_profile
		except InternProfile.DoesNotExist:
			profile = None
		day_hours = _daily_available_hours(profile, week_start)
		roster.append({
			'membership': membership,
			'profile': profile,
			'days': [
				{'date': week_start + timedelta(days=index), 'hours': hours}
				for index, hours in enumerate(day_hours)
			],
			'remaining_capacity': get_remaining_capacity_hours(profile, week_start) if profile else Decimal('0'),
			'skills': list(profile.skills.select_related('skill').all()) if profile else [],
			'profile_complete': bool(profile and profile.availability_slots.filter(is_active=True).exists()),
		})
	return render(request, 'teams/availability.html', {
		'team': team,
		'week_start': week_start,
		'week_end': week_start + timedelta(days=6),
		'previous_week': week_start - timedelta(days=7),
		'next_week': week_start + timedelta(days=7),
		'skills': team_skills,
		'selected_skill': selected_skill,
		'roster': roster,
	})


@login_required
@require_POST
def remove_team_intern(request, team_id, membership_id):
	team = _lead_team_or_404(request.user, team_id)
	with transaction.atomic():
		membership = get_object_or_404(
			TeamMembership.objects.select_for_update().select_related('user'),
			pk=membership_id,
			team=team,
			role=TeamMembership.Role.INTERN,
			is_active=True,
		)
		membership.is_active = False
		membership.left_at = timezone.now()
		membership.save(update_fields=('is_active', 'left_at'))
		ActivityLog.objects.create(
			actor=request.user,
			action='team.intern_removed',
			entity_type='TeamMembership',
			entity_id=str(membership.pk),
			metadata={'team_id': str(team.pk), 'intern_id': str(membership.user_id)},
		)
		Notification.objects.create(
			recipient=membership.user,
			notification_type=Notification.Type.SYSTEM,
			title='Team membership updated',
			message=f'Your active membership in {team.name} has ended. Your account and assignment history remain available.',
		)
	messages.success(request, f'{membership.user.get_full_name() or membership.user.email} was removed from {team.name}.')
	return redirect('team-roster', team_id=team.pk)
