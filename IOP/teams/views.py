from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from accounts.models import User
from audit.models import ActivityLog
from interns.models import InternProfile
from notifications.models import Notification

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
