from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.utils import timezone
from django.views.decorators.http import require_POST

from audit.models import ActivityLog
from notifications.models import Notification
from teams.models import TeamMembership

from .forms import InternProfileForm, InternSkillFormSet
from .models import InternProfile, InternSkill


def _get_own_intern_profile(user):
	is_intern = TeamMembership.objects.filter(
		user=user,
		role=TeamMembership.Role.INTERN,
		is_active=True,
		team__is_active=True,
	).exists()
	if not is_intern:
		raise PermissionDenied('This area is only available to active interns.')
	profile, _ = InternProfile.objects.get_or_create(user=user)
	return profile


@login_required
def profile_edit(request):
	profile = _get_own_intern_profile(request.user)
	if request.method == 'POST':
		profile_form = InternProfileForm(request.POST, instance=profile, user=request.user)
		skills_formset = InternSkillFormSet(request.POST, instance=profile, prefix='skills')
		profile_valid = profile_form.is_valid()
		skills_valid = skills_formset.is_valid()
		if profile_valid and skills_valid:
			with transaction.atomic():
				profile_form.save()
				changed_skill_count = sum(
					1 for form in skills_formset.forms if form.has_changed() and form.instance.pk
				)
				skills_formset.save()
				ActivityLog.objects.create(
					actor=request.user,
					action='intern.profile_updated',
					entity_type='InternProfile',
					entity_id=str(profile.pk),
					metadata={
						'skill_changes': changed_skill_count,
						'timezone': profile_form.cleaned_data['timezone'],
						'weekly_capacity': str(profile_form.cleaned_data['default_weekly_capacity']),
					},
				)
			messages.success(request, 'Your profile and skills have been saved. Changed skills need lead verification again.')
			return redirect('intern-profile')
		messages.error(request, 'Please review the highlighted fields.')
	else:
		profile_form = InternProfileForm(instance=profile, user=request.user)
		skills_formset = InternSkillFormSet(instance=profile, prefix='skills')
	return render(request, 'interns/profile_form.html', {
		'profile': profile,
		'profile_form': profile_form,
		'skills_formset': skills_formset,
	})


def _lead_teams(user):
	return TeamMembership.objects.filter(
		user=user,
		role=TeamMembership.Role.LEAD,
		is_active=True,
		team__is_active=True,
	).values_list('team_id', flat=True)


@login_required
def skill_verification_queue(request):
	team_ids = _lead_teams(request.user)
	if not team_ids.exists():
		raise PermissionDenied('Only active team leads can verify intern skills.')

	pending_skills = InternSkill.objects.filter(
		verification_status=InternSkill.VerificationStatus.SELF,
		intern__user__is_active=True,
		intern__user__memberships__team_id__in=team_ids,
		intern__user__memberships__role=TeamMembership.Role.INTERN,
		intern__user__memberships__is_active=True,
		intern__user__memberships__team__is_active=True,
	).select_related('intern__user', 'skill').distinct()
	return render(request, 'interns/skill_verification_queue.html', {
		'pending_skills': pending_skills,
		'pending_count': pending_skills.count(),
	})


@login_required
@require_POST
def verify_intern_skill(request, skill_id):
	team_ids = _lead_teams(request.user)
	if not team_ids.exists():
		raise PermissionDenied('Only active team leads can verify intern skills.')

	with transaction.atomic():
		intern_skill = get_object_or_404(
			InternSkill.objects.select_for_update().select_related('intern__user', 'skill').filter(
				pk=skill_id,
				verification_status=InternSkill.VerificationStatus.SELF,
				intern__user__is_active=True,
				intern__user__memberships__team_id__in=team_ids,
				intern__user__memberships__role=TeamMembership.Role.INTERN,
				intern__user__memberships__is_active=True,
				intern__user__memberships__team__is_active=True,
			).distinct(),
		)
		intern_skill.verification_status = InternSkill.VerificationStatus.VERIFIED
		intern_skill.verified_by = request.user
		intern_skill.verified_at = timezone.now()
		intern_skill.save(update_fields=('verification_status', 'verified_by', 'verified_at'))
		ActivityLog.objects.create(
			actor=request.user,
			action='intern.skill_verified',
			entity_type='InternSkill',
			entity_id=str(intern_skill.pk),
			metadata={
				'intern_id': str(intern_skill.intern_id),
				'skill_id': str(intern_skill.skill_id),
				'skill_name': intern_skill.skill.name,
			},
		)
		Notification.objects.create(
			recipient=intern_skill.intern.user,
			notification_type=Notification.Type.SYSTEM,
			title='A skill was verified',
			message=f'{intern_skill.skill.name} was verified by your team lead.',
		)

	messages.success(request, f'{intern_skill.skill.name} verified for {intern_skill.intern.user.get_full_name() or intern_skill.intern.user.email}.')
	return redirect('skill-verification-queue')
