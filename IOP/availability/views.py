from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from audit.models import ActivityLog
from interns.views import _get_own_intern_profile

from .forms import AvailabilityExceptionForm, AvailabilitySlotFormSet, WeeklyCapacityOverrideForm
from .models import AvailabilityException, WeeklyCapacityOverride


@login_required
def availability_manage(request):
	profile = _get_own_intern_profile(request.user)
	action = request.POST.get('action') if request.method == 'POST' else ''
	slots_formset = AvailabilitySlotFormSet(
		request.POST if action == 'save-recurring' else None,
		instance=profile,
		prefix='slots',
	)
	exception_form = AvailabilityExceptionForm(
		request.POST if action == 'add-exception' else None,
	)
	override_form = WeeklyCapacityOverrideForm(
		request.POST if action == 'add-override' else None,
		intern=profile,
	)

	if request.method == 'POST' and action == 'save-recurring':
		if slots_formset.is_valid():
			slots_formset.save()
			ActivityLog.objects.create(
				actor=request.user,
				action='intern.availability_updated',
				entity_type='InternProfile',
				entity_id=str(profile.pk),
				metadata={'active_slots': profile.availability_slots.filter(is_active=True).count()},
			)
			messages.success(request, 'Your recurring weekly availability is saved.')
			return redirect('intern-availability')
		messages.error(request, 'Please fix the availability errors below.')
	elif request.method == 'POST' and action == 'add-exception':
		if exception_form.is_valid():
			exception = exception_form.save(commit=False)
			exception.intern = profile
			exception.save()
			ActivityLog.objects.create(
				actor=request.user,
				action='intern.availability_exception_added',
				entity_type='AvailabilityException',
				entity_id=str(exception.pk),
				metadata={'type': exception.exception_type, 'start_at': exception.start_at.isoformat()},
			)
			messages.success(request, 'Your date-specific availability change was saved.')
			return redirect('intern-availability')
		messages.error(request, 'Please check the exception dates and times.')
	elif request.method == 'POST' and action == 'add-override':
		if override_form.is_valid():
			override = override_form.save(commit=False)
			override.intern = profile
			override.save()
			ActivityLog.objects.create(
				actor=request.user,
				action='intern.weekly_capacity_override_added',
				entity_type='WeeklyCapacityOverride',
				entity_id=str(override.pk),
				metadata={'week_start': override.week_start.isoformat(), 'hours': str(override.maximum_hours)},
			)
			messages.success(request, 'Your capacity override was saved for that week.')
			return redirect('intern-availability')
		messages.error(request, 'Please check the week and capacity values.')

	return render(request, 'availability/manage.html', {
		'profile': profile,
		'slots_formset': slots_formset,
		'exception_form': exception_form,
		'override_form': override_form,
		'exceptions': profile.availability_exceptions.all(),
		'overrides': profile.capacity_overrides.all(),
	})


@login_required
@require_POST
def delete_exception(request, exception_id):
	profile = _get_own_intern_profile(request.user)
	exception = get_object_or_404(AvailabilityException, pk=exception_id, intern=profile)
	exception_id_value = str(exception.pk)
	exception.delete()
	ActivityLog.objects.create(
		actor=request.user,
		action='intern.availability_exception_removed',
		entity_type='AvailabilityException',
		entity_id=exception_id_value,
	)
	messages.success(request, 'The availability exception was removed.')
	return redirect('intern-availability')


@login_required
@require_POST
def delete_override(request, override_id):
	profile = _get_own_intern_profile(request.user)
	override = get_object_or_404(WeeklyCapacityOverride, pk=override_id, intern=profile)
	override_id_value = str(override.pk)
	override.delete()
	ActivityLog.objects.create(
		actor=request.user,
		action='intern.weekly_capacity_override_removed',
		entity_type='WeeklyCapacityOverride',
		entity_id=override_id_value,
	)
	messages.success(request, 'The capacity override was removed.')
	return redirect('intern-availability')
