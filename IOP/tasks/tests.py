from datetime import timedelta

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from tasks.models import Task
from teams.models import Team, TeamMembership


class LeadTaskViewsTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.intern = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		self.other_lead = User.objects.create_user(email='outside@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Design')
		self.other_team = Team.objects.create(name='Video')
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		TeamMembership.objects.create(user=self.intern, team=self.team, role=TeamMembership.Role.INTERN)
		TeamMembership.objects.create(user=self.other_lead, team=self.other_team, role=TeamMembership.Role.LEAD)
		self.task = Task.objects.create(
			team=self.team,
			created_by=self.lead,
			title='Prepare social post',
			description='Create a draft post for the campaign.',
			deadline=timezone.now() + timedelta(days=3),
			hours_per_intern=2,
			status=Task.Status.OPEN,
		)

	def test_lead_lists_only_tasks_in_their_teams(self):
		other_task = Task.objects.create(
			team=self.other_team,
			created_by=self.other_lead,
			title='Edit intro',
			description='Edit the course intro clip.',
			deadline=timezone.now() + timedelta(days=3),
			hours_per_intern=2,
			status=Task.Status.OPEN,
		)
		self.client.force_login(self.lead)

		response = self.client.get(reverse('task-list'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.task.title)
		self.assertNotContains(response, other_task.title)

	def test_non_lead_cannot_open_another_teams_allocation_page(self):
		self.client.force_login(self.other_lead)
		response = self.client.get(reverse('task-allocation', args=(self.task.pk,)))
		self.assertEqual(response.status_code, 403)

	def test_task_creation_limits_team_choices_to_lead_memberships(self):
		self.client.force_login(self.lead)
		response = self.client.get(reverse('task-create'))
		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.team.name)
		self.assertNotContains(response, self.other_team.name)

	def test_lead_can_create_flexible_task_with_skill_requirement(self):
		from interns.models import Skill
		from tasks.models import TaskSkillRequirement

		skill = Skill.objects.create(name='Visual design', category='Design')
		deadline = timezone.localtime(timezone.now() + timedelta(days=3)).strftime('%Y-%m-%dT%H:%M')
		self.client.force_login(self.lead)
		response = self.client.post(reverse('task-create'), {
			'team': str(self.team.pk),
			'title': 'Prepare the social pack',
			'description': 'Create a set of campaign assets.',
			'priority': Task.Priority.MEDIUM,
			'scheduling_type': Task.SchedulingType.FLEXIBLE,
			'deadline': deadline,
			'required_interns': '1',
			'hours_per_intern': '3',
			'min_session_minutes': '60',
			'status': Task.Status.OPEN,
			'time_slots-TOTAL_FORMS': '3',
			'time_slots-INITIAL_FORMS': '0',
			'skills-TOTAL_FORMS': '3',
			'skills-INITIAL_FORMS': '0',
			'skills-0-skill': str(skill.pk),
			'skills-0-minimum_proficiency': '2',
			'skills-0-is_mandatory': 'on',
			'skills-0-require_verified': 'on',
		})

		self.assertRedirects(response, reverse('task-list'))
		task = Task.objects.get(title='Prepare the social pack')
		self.assertEqual(task.created_by, self.lead)
		self.assertEqual(task.skill_requirements.get().skill, skill)

	def test_fixed_task_requires_a_session_before_save(self):
		self.client.force_login(self.lead)
		start = timezone.localtime(timezone.now() + timedelta(days=2)).replace(hour=10, minute=0, second=0, microsecond=0)
		deadline = (start + timedelta(hours=2)).strftime('%Y-%m-%dT%H:%M')
		response = self.client.post(reverse('task-create'), {
			'team': str(self.team.pk),
			'title': 'Attend team review',
			'description': 'Join the project review.',
			'priority': Task.Priority.MEDIUM,
			'scheduling_type': Task.SchedulingType.FIXED,
			'start_at': start.strftime('%Y-%m-%dT%H:%M'),
			'deadline': deadline,
			'required_interns': '1',
			'hours_per_intern': '2',
			'min_session_minutes': '60',
			'status': Task.Status.DRAFT,
			'time_slots-TOTAL_FORMS': '3',
			'time_slots-INITIAL_FORMS': '0',
			'skills-TOTAL_FORMS': '3',
			'skills-INITIAL_FORMS': '0',
		})

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, 'Fixed-time tasks need at least one required session.', html=False)
		self.assertFalse(Task.objects.filter(title='Attend team review').exists())
