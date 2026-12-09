from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import PermissionDenied, ValidationError
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from availability.services import get_committed_hours
from availability.models import WeeklyCapacityOverride
from assignments.models import AssignmentWeeklyHours, CompletionFeedback, TaskAssignment
from assignments.services import OfferExpired, expire_offers, post_progress, respond_to_offer
from audit.models import ActivityLog
from interns.models import InternProfile
from notifications.models import Notification
from tasks.models import Task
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

	def test_incomplete_assignment_cannot_be_rated(self):
		self.client.force_login(self.lead)
		response = self.client.post(reverse('completion-feedback', args=(self.assignment.pk,)), {
			'rating': '4', 'on_time': 'True', 'comment': '', 'suggested_proficiency_change': '',
		})
		self.assertEqual(response.status_code, 404)
