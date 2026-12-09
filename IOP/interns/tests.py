from django.test import TestCase
from django.urls import reverse

from accounts.models import User
from audit.models import ActivityLog
from interns.models import InternProfile, InternSkill, Skill
from notifications.models import Notification
from teams.models import Team, TeamMembership


class InternProfileSelfServiceTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Profile Team')
		TeamMembership.objects.create(user=self.user, team=self.team, role=TeamMembership.Role.INTERN)
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		self.profile = InternProfile.objects.create(user=self.user)
		self.skill = Skill.objects.create(name='Data analysis', category='AI & Data')

	def test_intern_can_update_own_profile_and_add_self_declared_skill(self):
		self.client.force_login(self.user)
		response = self.client.post(reverse('intern-profile'), {
			'first_name': 'Taylor',
			'last_name': 'Intern',
			'bio': 'I enjoy making sense of useful data.',
			'experience_level': InternProfile.ExperienceLevel.INTERMEDIATE,
			'default_weekly_capacity': '12',
			'timezone': 'Asia/Karachi',
			'interests': 'Data storytelling',
			'skills-TOTAL_FORMS': '4',
			'skills-INITIAL_FORMS': '0',
			'skills-MIN_NUM_FORMS': '0',
			'skills-MAX_NUM_FORMS': '1000',
			'skills-0-skill': str(self.skill.pk),
			'skills-0-proficiency': '3',
			'skills-0-experience_months': '8',
		})

		self.assertEqual(response.status_code, 302)
		self.assertEqual(response.url, reverse('intern-profile'))
		self.user.refresh_from_db()
		self.profile.refresh_from_db()
		intern_skill = self.profile.skills.get(skill=self.skill)
		self.assertEqual(self.user.first_name, 'Taylor')
		self.assertEqual(self.profile.default_weekly_capacity, 12)
		self.assertEqual(intern_skill.proficiency, 3)
		self.assertEqual(intern_skill.verification_status, InternSkill.VerificationStatus.SELF)
		self.assertTrue(ActivityLog.objects.filter(actor=self.user, action='intern.profile_updated').exists())

	def test_editing_a_verified_skill_returns_it_to_self_declared(self):
		verified_skill = InternSkill.objects.create(
			intern=self.profile,
			skill=self.skill,
			proficiency=3,
			verification_status=InternSkill.VerificationStatus.VERIFIED,
			verified_by=self.lead,
		)
		self.client.force_login(self.user)
		response = self.client.post(reverse('intern-profile'), {
			'first_name': 'Taylor',
			'last_name': '',
			'bio': '',
			'experience_level': InternProfile.ExperienceLevel.BEGINNER,
			'default_weekly_capacity': '20',
			'timezone': 'Asia/Karachi',
			'interests': '',
			'skills-TOTAL_FORMS': '5',
			'skills-INITIAL_FORMS': '1',
			'skills-MIN_NUM_FORMS': '0',
			'skills-MAX_NUM_FORMS': '1000',
			'skills-0-id': str(verified_skill.pk),
			'skills-0-skill': str(self.skill.pk),
			'skills-0-proficiency': '4',
			'skills-0-experience_months': '12',
		})

		self.assertEqual(response.status_code, 302)
		self.assertEqual(response.url, reverse('intern-profile'))
		verified_skill.refresh_from_db()
		self.assertEqual(verified_skill.proficiency, 4)
		self.assertEqual(verified_skill.verification_status, InternSkill.VerificationStatus.SELF)
		self.assertIsNone(verified_skill.verified_by)

	def test_non_intern_cannot_access_intern_profile_editor(self):
		admin = User.objects.create_superuser(email='admin@example.com', password='test-pass-12345')
		self.client.force_login(admin)
		self.assertEqual(self.client.get(reverse('intern-profile')).status_code, 403)

	def test_team_lead_can_verify_a_team_intern_skill(self):
		intern_skill = InternSkill.objects.create(
			intern=self.profile,
			skill=self.skill,
			proficiency=4,
			experience_months=12,
		)
		self.client.force_login(self.lead)

		response = self.client.post(reverse('skill-verify', args=(intern_skill.pk,)))

		self.assertRedirects(response, reverse('skill-verification-queue'))
		intern_skill.refresh_from_db()
		self.assertEqual(intern_skill.verification_status, InternSkill.VerificationStatus.VERIFIED)
		self.assertEqual(intern_skill.verified_by, self.lead)
		self.assertIsNotNone(intern_skill.verified_at)
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='intern.skill_verified').exists())
		self.assertTrue(Notification.objects.filter(recipient=self.user, title='A skill was verified').exists())

	def test_lead_queue_only_shows_skills_from_their_team(self):
		own_skill = InternSkill.objects.create(intern=self.profile, skill=self.skill, proficiency=3)
		other_team = Team.objects.create(name='Other Team')
		other_lead = User.objects.create_user(email='other-lead@example.com', password='test-pass-12345')
		other_intern = User.objects.create_user(email='other-intern@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=other_lead, team=other_team, role=TeamMembership.Role.LEAD)
		TeamMembership.objects.create(user=other_intern, team=other_team, role=TeamMembership.Role.INTERN)
		other_profile = InternProfile.objects.create(user=other_intern)
		other_skill = Skill.objects.create(name='Video editing')
		other_intern_skill = InternSkill.objects.create(intern=other_profile, skill=other_skill, proficiency=2)
		self.client.force_login(self.lead)

		response = self.client.get(reverse('skill-verification-queue'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.skill.name)
		self.assertNotContains(response, other_skill.name)
		self.assertEqual(list(response.context['pending_skills']), [own_skill])
		self.assertEqual(self.client.post(reverse('skill-verify', args=(other_intern_skill.pk,))).status_code, 404)
		other_intern_skill.refresh_from_db()
		self.assertEqual(other_intern_skill.verification_status, InternSkill.VerificationStatus.SELF)

	def test_intern_cannot_access_lead_skill_verification_queue(self):
		self.client.force_login(self.user)
		self.assertEqual(self.client.get(reverse('skill-verification-queue')).status_code, 403)
