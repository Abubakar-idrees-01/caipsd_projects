from django.contrib.auth.decorators import login_required
from django.shortcuts import render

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
	return render(request, 'accounts/dashboard.html', {
		'memberships': memberships,
		'is_lead': is_lead,
		'is_intern': is_intern,
		'unread_notifications': request.user.notifications.filter(read_at__isnull=True).count(),
	})
