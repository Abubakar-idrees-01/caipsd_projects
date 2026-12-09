from datetime import datetime, time, timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from availability.services import get_committed_hours
from availability.models import WeeklyCapacityOverride
from assignments.models import AssignmentWeeklyHours, CompletionFeedback, TaskAssignment, TaskProgressUpdate
from assignments.services import OfferExpired, expire_offers, post_progress, reassign_accepted_work, respond_to_offer
from availability.models import AvailabilitySlot
from audit.models import ActivityLog
from interns.models import InternProfile
from notifications.models import Notification
from tasks.models import Task, TaskTimeSlot
from teams.models import Team, TeamMembership


class AssignmentWorkflowTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.intern_user = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		self.other_user = User.objects.create_user(email='other@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='AI and Technology')
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		self.profile = InternProfile.objects.create(user=self.intern_user, default_weekly_capacity=20)
		self.task = Task.objects.create(
			team=self.team,
			created_by=self.lead,
			title='Prepare evaluation notes',
			description='Write a concise evaluation summary.',
			deadline=timezone.now() + timedelta(days=5),
			hours_per_intern=4,
			status=Task.Status.OPEN,
		)
		self.assignment = TaskAssignment.objects.create(
			task=self.task,
			intern=self.profile,
			allocated_hours=4,
			approved_by=self.lead,
		)

	def test_only_assigned_intern_can_respond(self):
		with self.assertRaises(PermissionDenied):
			respond_to_offer(self.assignment.pk, user=self.other_user, accept=True)
		accepted = respond_to_offer(self.assignment.pk, user=self.intern_user, accept=True)
		self.assertEqual(accepted.status, TaskAssignment.Status.ACCEPTED)

	def test_declined_offer_releases_reserved_capacity(self):
		week_start = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
		AssignmentWeeklyHours.objects.create(assignment=self.assignment, week_start=week_start, hours=4)
		self.assertEqual(get_committed_hours(self.profile, week_start), Decimal('4'))

		respond_to_offer(self.assignment.pk, user=self.intern_user, accept=False)

		self.assertEqual(get_committed_hours(self.profile, week_start), Decimal('0'))

	def test_expired_offer_is_marked_and_capacity_released(self):
		week_start = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
		AssignmentWeeklyHours.objects.create(assignment=self.assignment, week_start=week_start, hours=4)
		self.assignment.offer_expires_at = timezone.now() - timedelta(seconds=1)
		self.assignment.save(update_fields=('offer_expires_at',))

		with self.assertRaises(OfferExpired):
			respond_to_offer(self.assignment.pk, user=self.intern_user, accept=True)

		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.EXPIRED)
		self.assertEqual(get_committed_hours(self.profile, week_start), Decimal('0'))

	def test_expiry_service_counts_due_offers(self):
		self.assertEqual(expire_offers(now=timezone.now() + timedelta(days=3)), 1)
		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.EXPIRED)
		self.assertTrue(Notification.objects.filter(recipient=self.lead, title__icontains='expired').exists())
		self.assertTrue(ActivityLog.objects.filter(action='offer.expired').exists())

	def test_progress_cannot_exceed_effort_or_move_backwards(self):
		respond_to_offer(self.assignment.pk, user=self.intern_user, accept=True)
		post_progress(self.assignment.pk, user=self.intern_user, progress_percentage=50, hours_spent=Decimal('2'))
		self.assertTrue(Notification.objects.filter(recipient=self.lead, title__icontains='progress').exists())
		with self.assertRaisesMessage(ValidationError, 'Progress cannot move backwards.'):
			post_progress(self.assignment.pk, user=self.intern_user, progress_percentage=25, hours_spent=Decimal('0'))
		with self.assertRaisesMessage(ValidationError, 'Reported hours exceed the allocated task hours.'):
			post_progress(self.assignment.pk, user=self.intern_user, progress_percentage=75, hours_spent=Decimal('3'))

	def test_team_lead_can_rate_completed_assignment(self):
		respond_to_offer(self.assignment.pk, user=self.intern_user, accept=True)
		post_progress(self.assignment.pk, user=self.intern_user, progress_percentage=100, hours_spent=Decimal('4'))
		self.client.force_login(self.lead)

		response = self.client.post(reverse('completion-feedback', args=(self.assignment.pk,)), {
			'rating': '5',
			'on_time': 'True',
			'comment': 'Clear, careful work and a helpful handover.',
			'suggested_proficiency_change': '1',
		})

		self.assertRedirects(response, reverse('task-allocation', args=(self.task.pk,)))
		feedback = CompletionFeedback.objects.get(assignment=self.assignment)
		self.assertEqual(feedback.rated_by, self.lead)
		self.assertEqual(feedback.rating, 5)
		self.assertTrue(feedback.on_time)
		self.assertEqual(feedback.suggested_proficiency_change, 1)
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='assignment.completion_feedback_saved').exists())
		self.assertTrue(Notification.objects.filter(recipient=self.intern_user, title='Your work received team feedback').exists())
		review = self.client.get(reverse('task-allocation', args=(self.task.pk,)))
		self.assertEqual(review.status_code, 200)
		self.assertContains(review, 'COMPLETION FEEDBACK')
		self.assertContains(review, 'Update feedback')

	def test_only_lead_for_assignment_team_can_submit_feedback(self):
		respond_to_offer(self.assignment.pk, user=self.intern_user, accept=True)
		post_progress(self.assignment.pk, user=self.intern_user, progress_percentage=100, hours_spent=Decimal('4'))
		other_team = Team.objects.create(name='Other Feedback Team')
		TeamMembership.objects.create(user=self.other_user, team=other_team, role=TeamMembership.Role.LEAD)
		self.client.force_login(self.other_user)

		response = self.client.post(reverse('completion-feedback', args=(self.assignment.pk,)), {
			'rating': '4', 'on_time': 'True', 'comment': '', 'suggested_proficiency_change': '',
		})

		self.assertEqual(response.status_code, 404)
		self.assertFalse(CompletionFeedback.objects.filter(assignment=self.assignment).exists())


class AcceptedWorkReassignmentTests(TestCase):
	def setUp(self):
		self.lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		self.old_intern_user = User.objects.create_user(email='old-intern@example.com', password='test-pass-12345')
		self.new_intern_user = User.objects.create_user(email='new-intern@example.com', password='test-pass-12345')
		self.outside_lead = User.objects.create_user(email='outside-lead@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Reassignment Team')
		self.outside_team = Team.objects.create(name='Outside Team')
		TeamMembership.objects.create(user=self.lead, team=self.team, role=TeamMembership.Role.LEAD)
		TeamMembership.objects.create(user=self.old_intern_user, team=self.team, role=TeamMembership.Role.INTERN)
		TeamMembership.objects.create(user=self.new_intern_user, team=self.team, role=TeamMembership.Role.INTERN)
		TeamMembership.objects.create(user=self.outside_lead, team=self.outside_team, role=TeamMembership.Role.LEAD)
		self.old_profile = InternProfile.objects.create(user=self.old_intern_user, default_weekly_capacity=12)
		self.new_profile = InternProfile.objects.create(user=self.new_intern_user, default_weekly_capacity=12)
		for profile in (self.old_profile, self.new_profile):
			for weekday in range(7):
				AvailabilitySlot.objects.create(
					intern=profile,
					weekday=weekday,
					start_time=time(0),
					end_time=time(23, 59),
				)
		self.task = Task.objects.create(
			team=self.team,
			created_by=self.lead,
			title='Create campaign analysis',
			description='Review campaign results and prepare a clear summary.',
			start_at=timezone.now(),
			deadline=timezone.now() + timedelta(days=7),
			hours_per_intern=8,
			status=Task.Status.ASSIGNED,
		)
		self.assignment = TaskAssignment.objects.create(
			task=self.task,
			intern=self.old_profile,
			allocated_hours=8,
			approved_by=self.lead,
			status=TaskAssignment.Status.IN_PROGRESS,
		)
		self.progress = TaskProgressUpdate.objects.create(
			assignment=self.assignment,
			updated_by=self.old_intern_user,
			progress_percentage=25,
			hours_spent=2,
			comment='Initial review complete.',
		)
		self.week_start = timezone.localdate() - timedelta(days=timezone.localdate().weekday())
		AssignmentWeeklyHours.objects.create(assignment=self.assignment, week_start=self.week_start, hours=8)

	def test_reassign_creates_remaining_task_and_excludes_previous_intern(self):
		replacement_task, run = reassign_accepted_work(
			self.assignment.pk,
			lead=self.lead,
			reason='The original intern is unavailable for the remaining work.',
		)

		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.CANCELLED)
		self.task.refresh_from_db()
		self.assertEqual(self.task.status, Task.Status.CANCELLED)
		self.assertIn('unavailable for the remaining work', self.assignment.closed_reason)
		self.assertEqual(self.assignment.progress_updates.get().pk, self.progress.pk)
		self.assertEqual(replacement_task.reassignment_of, self.assignment)
		self.assertEqual(replacement_task.hours_per_intern, Decimal('6'))
		self.assertEqual(replacement_task.deadline, self.task.deadline)
		self.assertEqual(run.task, replacement_task)
		self.assertFalse(run.recommendations.filter(intern=self.old_profile).exists())
		self.assertTrue(run.recommendations.filter(intern=self.new_profile, eligible=True).exists())
		self.assertEqual(get_committed_hours(self.old_profile, self.week_start), Decimal('0'))
		self.assertEqual(get_committed_hours(self.new_profile, self.week_start), Decimal('0'))
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='assignment.accepted_work_reassigned').exists())
		self.assertTrue(Notification.objects.filter(recipient=self.old_intern_user, title='Your assignment was reassigned').exists())

	def test_replacement_approval_links_both_assignment_records(self):
		replacement_task, run = reassign_accepted_work(
			self.assignment.pk,
			lead=self.lead,
			reason='Move remaining work to an available teammate.',
		)
		recommendation = run.recommendations.get(intern=self.new_profile, eligible=True)
		self.client.force_login(self.lead)

		response = self.client.post(reverse('recommendation-approve', args=(recommendation.pk,)))

		self.assertRedirects(response, reverse('task-allocation', args=(replacement_task.pk,)))
		replacement = TaskAssignment.objects.get(task=replacement_task)
		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.replaced_by, replacement)
		self.assertEqual(replacement.task, replacement_task)
		self.assertEqual(replacement.status, TaskAssignment.Status.OFFERED)
		self.assertTrue(Notification.objects.filter(
			recipient=self.old_intern_user,
			title='A new intern was offered the remaining work',
		).exists())
		self.assertTrue(ActivityLog.objects.filter(actor=self.lead, action='assignment.replacement_offer_created').exists())

	def test_lead_can_start_reassignment_from_review_and_intern_cannot(self):
		self.client.force_login(self.lead)
		response = self.client.post(reverse('assignment-reassign', args=(self.assignment.pk,)), {
			'reason': 'Transfer remaining analysis to the available intern.',
		})
		replacement_task = Task.objects.get(reassignment_of=self.assignment)
		self.assertRedirects(response, reverse('task-allocation', args=(replacement_task.pk,)))

		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.CANCELLED)

		self.assignment.status = TaskAssignment.Status.IN_PROGRESS
		self.assignment.save(update_fields=('status',))
		self.client.force_login(self.old_intern_user)
		response = self.client.post(reverse('assignment-reassign', args=(self.assignment.pk,)), {
			'reason': 'Try to replace my assignment.',
		})
		self.assertEqual(response.status_code, 403)

	def test_reassignment_requires_reason_and_a_team_lead(self):
		with self.assertRaisesMessage(ValidationError, 'reason is required'):
			reassign_accepted_work(self.assignment.pk, lead=self.lead, reason='  ')
		with self.assertRaises(PermissionDenied):
			reassign_accepted_work(self.assignment.pk, lead=self.outside_lead, reason='Move this work.')
		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.IN_PROGRESS)

	def test_task_stays_active_when_other_interns_still_have_assignments(self):
		TaskAssignment.objects.create(
			task=self.task,
			intern=self.new_profile,
			allocated_hours=2,
			approved_by=self.lead,
			status=TaskAssignment.Status.ACCEPTED,
		)

		reassign_accepted_work(self.assignment.pk, lead=self.lead, reason='Transfer only this intern’s remaining work.')

		self.task.refresh_from_db()
		self.assertEqual(self.task.status, Task.Status.ASSIGNED)

	def test_fixed_task_requires_enough_future_sessions(self):
		self.task.scheduling_type = Task.SchedulingType.FIXED
		self.task.save(update_fields=('scheduling_type',))
		TaskTimeSlot.objects.create(
			task=self.task,
			start_at=timezone.now() - timedelta(hours=2),
			end_at=timezone.now() - timedelta(hours=1),
		)

		with self.assertRaisesMessage(ValidationError, 'Not enough future fixed sessions'):
			reassign_accepted_work(self.assignment.pk, lead=self.lead, reason='Needs a replacement.')
		self.assignment.refresh_from_db()
		self.assertEqual(self.assignment.status, TaskAssignment.Status.IN_PROGRESS)
		self.assertFalse(Task.objects.filter(reassignment_of=self.assignment).exists())

	def test_fixed_task_reassignment_copies_remaining_future_sessions(self):
		self.task.scheduling_type = Task.SchedulingType.FIXED
		self.task.save(update_fields=('scheduling_type',))
		first_day = timezone.localtime(timezone.now()).date() + timedelta(days=1)
		for day_offset, start_hour in ((1, 9), (2, 13)):
			start_at = timezone.make_aware(datetime.combine(first_day + timedelta(days=day_offset - 1), time(start_hour)))
			TaskTimeSlot.objects.create(task=self.task, start_at=start_at, end_at=start_at + timedelta(hours=3))

		replacement_task, run = reassign_accepted_work(
			self.assignment.pk,
			lead=self.lead,
			reason='Preserve the two remaining scheduled review sessions.',
		)

		self.assertEqual(replacement_task.scheduling_type, Task.SchedulingType.FIXED)
		self.assertEqual(replacement_task.hours_per_intern, Decimal('6'))
		self.assertEqual(replacement_task.time_slots.count(), 2)
		self.assertTrue(run.recommendations.filter(intern=self.new_profile, eligible=True).exists())

	def test_incomplete_assignment_cannot_be_rated(self):
		self.client.force_login(self.lead)
		response = self.client.post(reverse('completion-feedback', args=(self.assignment.pk,)), {
			'rating': '4', 'on_time': 'True', 'comment': '', 'suggested_proficiency_change': '',
		})
		self.assertEqual(response.status_code, 404)
