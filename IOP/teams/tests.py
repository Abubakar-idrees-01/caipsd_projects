from datetime import date, time, timedelta
from decimal import Decimal

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import ActivityLog
from availability.models import AvailabilitySlot
from interns.models import InternProfile, InternSkill, Skill
from notifications.models import Notification

from .models import Team, TeamMembership


class TeamRosterTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Roster Team')
		self.lead_membership = TeamMembership.objects.create(
			user=self.lead,
			team=self.team,
			role=TeamMembership.Role.LEAD,
		)

	def test_lead_can_add_existing_account_to_their_team(self):
		intern = User.objects.create_user(email='new-intern@example.com', password='test-pass-12345')
		self.client.force_login(self.lead)

		response = self.client.post(reverse('team-roster', args=(self.team.pk,)), {'email': intern.email})

		self.assertRedirects(response, reverse('team-roster', args=(self.team.pk,)))
		membership = TeamMembership.objects.get(user=intern, team=self.team)
		self.assertEqual(membership.role, TeamMembership.Role.INTERN)
		self.assertTrue(membership.is_active)
		self.assertTrue(InternProfile.objects.filter(user=intern).exists())
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='team.intern_added').exists())
		self.assertTrue(Notification.objects.filter(recipient=intern, title='You joined a team').exists())
		roster = self.client.get(reverse('team-roster', args=(self.team.pk,)))
		self.assertEqual(roster.status_code, 200)
		self.assertContains(roster, intern.email)

	def test_lead_can_reactivate_former_intern_membership(self):
		intern = User.objects.create_user(email='former-intern@example.com', password='test-pass-12345')
		membership = TeamMembership.objects.create(
			user=intern,
			team=self.team,
			role=TeamMembership.Role.INTERN,
			is_active=False,
		)
		self.client.force_login(self.lead)

		response = self.client.post(reverse('team-roster', args=(self.team.pk,)), {'email': intern.email})

		self.assertRedirects(response, reverse('team-roster', args=(self.team.pk,)))
		membership.refresh_from_db()
		self.assertTrue(membership.is_active)
		self.assertIsNone(membership.left_at)
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='team.intern_reactivated').exists())

	def test_lead_cannot_add_staff_or_unknown_accounts(self):
		admin = User.objects.create_superuser(email='admin@example.com', password='test-pass-12345')
		self.client.force_login(self.lead)

		for email in (admin.email, 'missing@example.com'):
			response = self.client.post(reverse('team-roster', args=(self.team.pk,)), {'email': email})
			self.assertEqual(response.status_code, 200)
			self.assertTrue(response.context['add_form'].errors)
		self.assertFalse(TeamMembership.objects.filter(team=self.team, role=TeamMembership.Role.INTERN).exists())

	def test_nonlead_cannot_open_another_teams_roster(self):
		other_team = Team.objects.create(name='Private Team')
		other_lead = User.objects.create_user(email='other-lead@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=other_lead, team=other_team, role=TeamMembership.Role.LEAD)
		self.client.force_login(self.lead)

		self.assertEqual(self.client.get(reverse('team-roster', args=(other_team.pk,))).status_code, 404)

	def test_removing_member_is_audited_and_keeps_user_account(self):
		intern = User.objects.create_user(email='active-intern@example.com', password='test-pass-12345')
		membership = TeamMembership.objects.create(user=intern, team=self.team, role=TeamMembership.Role.INTERN)
		self.client.force_login(self.lead)

		response = self.client.post(reverse('team-intern-remove', args=(self.team.pk, membership.pk)))

		self.assertRedirects(response, reverse('team-roster', args=(self.team.pk,)))
		membership.refresh_from_db()
		intern.refresh_from_db()
		self.assertFalse(membership.is_active)
		self.assertIsNotNone(membership.left_at)
		self.assertTrue(intern.is_active)
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='team.intern_removed').exists())
		self.assertTrue(Notification.objects.filter(recipient=intern, title='Team membership updated').exists())

	def test_intern_cannot_remove_another_member(self):
		intern = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		membership = TeamMembership.objects.create(user=intern, team=self.team, role=TeamMembership.Role.INTERN)
		self.client.force_login(intern)

		self.assertEqual(self.client.post(reverse('team-intern-remove', args=(self.team.pk, membership.pk))).status_code, 404)


class TeamAvailabilityViewTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.intern_user = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Availability Team')
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		TeamMembership.objects.create(user=self.intern_user, team=self.team, role=TeamMembership.Role.INTERN)
		self.profile = InternProfile.objects.create(user=self.intern_user, default_weekly_capacity=10, timezone='Asia/Karachi')
		self.skill = Skill.objects.create(name='Data analysis', category='AI & Data')
		InternSkill.objects.create(intern=self.profile, skill=self.skill, proficiency=3)
		self.week_start = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
		AvailabilitySlot.objects.create(intern=self.profile, weekday=0, start_time=time(9), end_time=time(12))
		AvailabilitySlot.objects.create(intern=self.profile, weekday=1, start_time=time(13), end_time=time(15))

	def test_lead_sees_timezone_aware_weekly_hours_capacity_and_skill_filter(self):
		self.client.force_login(self.lead)

		response = self.client.get(reverse('team-availability', args=(self.team.pk,)), {
			'week': self.week_start.isoformat(),
			'skill': str(self.skill.pk),
		})

		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context['roster']), 1)
		row = response.context['roster'][0]
		self.assertEqual(row['days'][0]['hours'], Decimal('3'))
		self.assertEqual(row['days'][1]['hours'], Decimal('2'))
		self.assertEqual(row['remaining_capacity'], Decimal('10'))
		self.assertContains(response, self.intern_user.email)
		self.assertContains(response, 'Data analysis')

	def test_lead_cannot_view_another_teams_availability(self):
		other_team = Team.objects.create(name='Private Availability Team')
		other_lead = User.objects.create_user(email='other-lead@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=other_lead, team=other_team, role=TeamMembership.Role.LEAD)
		self.client.force_login(self.lead)

		self.assertEqual(self.client.get(reverse('team-availability', args=(other_team.pk,))).status_code, 404)

	def test_team_lead_can_open_team_report(self):
		self.client.force_login(self.lead)

		response = self.client.get(reverse('team-reports', args=(self.team.pk,)))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'TEAM LEAD WORKSPACE · REPORTS')
		self.assertEqual(response.context['metrics']['intern_count'], 1)

	def test_other_lead_cannot_open_team_report(self):
		other_team = Team.objects.create(name='Other Report Team')
		other_lead = User.objects.create_user(email='report-lead@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=other_lead, team=other_team, role=TeamMembership.Role.LEAD)
		self.client.force_login(other_lead)

		response = self.client.get(reverse('team-reports', args=(self.team.pk,)))

		self.assertEqual(response.status_code, 404)

	def test_invalid_skill_filter_does_not_break_team_view(self):
		self.client.force_login(self.lead)
		response = self.client.get(reverse('team-availability', args=(self.team.pk,)), {'skill': 'not-a-uuid'})
		self.assertEqual(response.status_code, 200)
		self.assertEqual(len(response.context['roster']), 1)
