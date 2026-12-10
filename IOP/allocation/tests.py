from datetime import time, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.db.models import Sum
from django.test import TestCase
from django.utils import timezone

from accounts.models import User
from allocation.engine import approve_recommendation, evaluate_candidate, run_allocation, _reliability_factor
from allocation.models import AllocationRun, CandidateRecommendation
from assignments.models import AssignmentSession, AssignmentWeeklyHours, CompletionFeedback, TaskAssignment
from availability.models import AvailabilitySlot
from interns.models import InternProfile, InternSkill, Skill
from tasks.models import Task, TaskSkillRequirement, TaskTimeSlot
from teams.models import Team, TeamMembership


class AllocationEngineTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.other = User.objects.create_user(email='other@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Web Development')
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		self.profile_user = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=self.profile_user, team=self.team, role=TeamMembership.Role.INTERN)
		self.profile = InternProfile.objects.create(user=self.profile_user, default_weekly_capacity=12)
		self.skill = Skill.objects.create(name='Django', category='Web')
		self.intern_skill = InternSkill.objects.create(intern=self.profile, skill=self.skill, proficiency=4)
		self.task = Task.objects.create(
			team=self.team,
			created_by=self.lead,
			title='Build an API endpoint',
			description='Build and test a small endpoint.',
			deadline=timezone.now() + timedelta(days=8),
			hours_per_intern=4,
			min_session_minutes=60,
			status=Task.Status.OPEN,
		)
		TaskSkillRequirement.objects.create(
			task=self.task,
			skill=self.skill,
			minimum_proficiency=3,
			is_mandatory=True,
			require_verified=True,
		)
		self._set_availability(self.profile)

	def _set_availability(self, profile):
		AvailabilitySlot.objects.create(
			intern=profile,
			weekday=timezone.localdate().weekday(),
			start_time=time(0),
			end_time=time(23, 59),
		)

	def _verify_primary_skill(self):
		self.intern_skill.verification_status = InternSkill.VerificationStatus.VERIFIED
		self.intern_skill.verified_by = self.lead
		self.intern_skill.save()

	def test_unverified_required_skill_excludes_candidate_with_reason(self):
		result = evaluate_candidate(self.task, self.profile)
		self.assertFalse(result.eligible)
		self.assertIn('must be lead-verified', result.explanation)

	def test_run_saves_scored_recommendation_and_weight_snapshot(self):
		self._verify_primary_skill()

		run = run_allocation(self.task, initiated_by=self.lead)

		recommendation = run.recommendations.get(intern=self.profile)
		self.assertEqual(run.algorithm_version, 'mvp-1')
		self.assertEqual(run.weights_snapshot, {
			'skill_match': 30,
			'availability_fit': 25,
			'capacity_fit': 15,
			'fairness': 10,
			'reliability': 10,
			'training_growth': 10,
		})
		self.assertTrue(recommendation.eligible)
		self.assertGreater(recommendation.match_score, 0)
		self.assertEqual(recommendation.score_breakdown['skill_match'], 80)
		self.assertIn('Meets the required skills', recommendation.explanation)

	def test_self_declared_skill_counts_at_eighty_percent(self):
		requirement = self.task.skill_requirements.get()
		requirement.require_verified = False
		requirement.save(update_fields=('require_verified',))

		result = evaluate_candidate(self.task, self.profile)

		self.assertTrue(result.eligible, result.explanation)
		self.assertEqual(result.breakdown['skill_match'], 64)

	def test_reliability_is_neutral_until_three_tasks_are_completed(self):
		self.assertEqual(_reliability_factor(self.profile), Decimal('50'))
		for rating in (1, 1):
			completed = TaskAssignment.objects.create(
				task=self.task,
				intern=self.profile,
				allocated_hours=1,
				approved_by=self.lead,
				status=TaskAssignment.Status.COMPLETED,
				completed_at=timezone.now(),
			)
			CompletionFeedback.objects.create(
				assignment=completed,
				rated_by=self.lead,
				rating=rating,
				on_time=False,
			)
		self.assertEqual(_reliability_factor(self.profile), Decimal('50'))
		third = TaskAssignment.objects.create(
			task=self.task,
			intern=self.profile,
			allocated_hours=1,
			approved_by=self.lead,
			status=TaskAssignment.Status.COMPLETED,
			completed_at=timezone.now(),
		)
		CompletionFeedback.objects.create(
			assignment=third,
			rated_by=self.lead,
			rating=5,
			on_time=True,
		)
		self.assertEqual(_reliability_factor(self.profile), Decimal('40'))

	def test_allocation_run_requires_a_lead_for_task_team(self):
		with self.assertRaises(PermissionDenied):
			run_allocation(self.task, initiated_by=self.other)
		self.assertEqual(AllocationRun.objects.count(), 0)

	def test_no_feasible_candidates_is_recorded_not_forced(self):
		run = run_allocation(self.task, initiated_by=self.lead)
		self.assertEqual(run.status, AllocationRun.Status.NO_FEASIBLE)
		self.assertFalse(run.recommendations.get(intern=self.profile).eligible)
		self.assertFalse(TaskAssignment.objects.exists())

	def test_approval_revalidates_and_reserves_weekly_capacity(self):
		self._verify_primary_skill()
		run = run_allocation(self.task, initiated_by=self.lead)
		recommendation = run.recommendations.get(intern=self.profile)

		assignment = approve_recommendation(recommendation.pk, approved_by=self.lead)

		self.assertEqual(assignment.status, TaskAssignment.Status.OFFERED)
		self.assertEqual(assignment.allocated_hours, Decimal('4'))
		self.assertEqual(CandidateRecommendation.objects.get(pk=recommendation.pk).decision,
						 CandidateRecommendation.Decision.APPROVED)
		self.assertEqual(
			AssignmentWeeklyHours.objects.filter(assignment=assignment).aggregate(total=Sum('hours'))['total'],
			Decimal('4'),
		)
		self.assertEqual(Task.objects.get(pk=self.task.pk).status, Task.Status.ASSIGNED)

	def test_non_top_candidate_requires_override_reason(self):
		self._verify_primary_skill()
		second_user = User.objects.create_user(email='second@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=second_user, team=self.team, role=TeamMembership.Role.INTERN)
		second_profile = InternProfile.objects.create(user=second_user, default_weekly_capacity=12)
		InternSkill.objects.create(
			intern=second_profile,
			skill=self.skill,
			proficiency=4,
			verification_status=InternSkill.VerificationStatus.VERIFIED,
			verified_by=self.lead,
		)
		self._set_availability(second_profile)
		run = run_allocation(self.task, initiated_by=self.lead)
		recommendations = list(run.recommendations.filter(eligible=True).order_by('-match_score'))
		recommendations[0].match_score = Decimal('99')
		recommendations[0].save(update_fields=('match_score',))
		lower = list(run.recommendations.filter(eligible=True).order_by('-match_score'))[1]
		with self.assertRaisesMessage(ValidationError, 'reason is required'):
			approve_recommendation(lower.pk, approved_by=self.lead)
		assignment = approve_recommendation(lower.pk, approved_by=self.lead, override_reason='Different workload fit.')
		self.assertEqual(assignment.override_reason, 'Different workload fit.')

	def test_fixed_task_requires_available_session_and_reserves_it(self):
		self._verify_primary_skill()
		start_at = timezone.localtime(timezone.now()) + timedelta(days=2)
		start_at = start_at.replace(hour=10, minute=0, second=0, microsecond=0)
		end_at = start_at + timedelta(hours=2)
		AvailabilitySlot.objects.create(
			intern=self.profile,
			weekday=start_at.weekday(),
			start_time=time(9),
			end_time=time(12),
		)
		fixed_task = Task.objects.create(
			team=self.team,
			created_by=self.lead,
			title='Attend an evaluation session',
			description='Join the evaluation and take notes.',
			scheduling_type=Task.SchedulingType.FIXED,
			start_at=start_at,
			deadline=end_at + timedelta(days=1),
			hours_per_intern=2,
			min_session_minutes=60,
			status=Task.Status.OPEN,
		)
		TaskSkillRequirement.objects.create(
			task=fixed_task,
			skill=self.skill,
			minimum_proficiency=3,
			is_mandatory=True,
			require_verified=True,
		)
		TaskTimeSlot.objects.create(task=fixed_task, start_at=start_at, end_at=end_at)

		run = run_allocation(fixed_task, initiated_by=self.lead)
		recommendation = run.recommendations.get(intern=self.profile)
		self.assertTrue(recommendation.eligible, recommendation.explanation)

		assignment = approve_recommendation(recommendation.pk, approved_by=self.lead)

		session = AssignmentSession.objects.get(assignment=assignment)
		self.assertEqual(session.start_at, start_at)
		self.assertEqual(session.end_at, end_at)

	def test_flexible_task_does_not_count_availability_before_its_start(self):
		self._verify_primary_skill()
		self.task.start_at = timezone.now() + timedelta(hours=3)
		self.task.deadline = timezone.now() + timedelta(hours=4)
		self.task.hours_per_intern = 2
		self.task.save()

		result = evaluate_candidate(self.task, self.profile)

		self.assertFalse(result.eligible)
		self.assertTrue(any('Insufficient usable time or capacity' in reason for reason in result.reasons))
