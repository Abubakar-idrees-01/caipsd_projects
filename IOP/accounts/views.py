from django.contrib.auth.decorators import login_required
from django.db import connection
from django.http import JsonResponse
from django.shortcuts import render

from interns.models import InternProfile, InternSkill
from teams.models import TeamMembership

def home(request):
	if request.user.is_authenticated:
		return dashboard(request)
	return render(request, 'accounts/home.html')


@login_required
def dashboard(request):
	memberships = request.user.memberships.filter(is_active=True).select_related('team')
	is_lead = memberships.filter(role=TeamMembership.Role.LEAD, team__is_active=True).exists()
	is_intern = memberships.filter(role=TeamMembership.Role.INTERN, team__is_active=True).exists()
	pending_skill_verifications = 0
	if is_lead:
		lead_team_ids = memberships.filter(role=TeamMembership.Role.LEAD, team__is_active=True).values_list('team_id', flat=True)
		pending_skill_verifications = InternSkill.objects.filter(
			verification_status=InternSkill.VerificationStatus.SELF,
			intern__user__memberships__team_id__in=lead_team_ids,
			intern__user__memberships__role=TeamMembership.Role.INTERN,
			intern__user__memberships__is_active=True,
			intern__user__memberships__team__is_active=True,
		).distinct().count()
	profile_complete = False
	if is_intern:
		try:
			profile = request.user.intern_profile
		except InternProfile.DoesNotExist:
			profile = None
		profile_complete = bool(
			profile
			and profile.availability_slots.filter(is_active=True).exists()
			and profile.skills.exists()
		)
	return render(request, 'accounts/dashboard.html', {
		'memberships': memberships,
		'is_lead': is_lead,
		'is_intern': is_intern,
		'profile_complete': profile_complete,
		'pending_skill_verifications': pending_skill_verifications,
		'unread_notifications': request.user.notifications.filter(read_at__isnull=True).count(),
	})

def health(request):
	try:
		with connection.cursor() as cursor:
			cursor.execute('SELECT 1')
			cursor.fetchone()
	except Exception:
		return JsonResponse({'status': 'unhealthy'}, status=503)
	return JsonResponse({'status': 'healthy', 'database': 'connected'})
