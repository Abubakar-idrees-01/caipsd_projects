from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import redirect, render

from audit.models import ActivityLog
from teams.models import TeamMembership

from .forms import InternProfileForm, InternSkillFormSet
from .models import InternProfile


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
