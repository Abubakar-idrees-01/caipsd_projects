from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from accounts.models import User
from audit.models import ActivityLog

from .models import Notification


class NotificationInboxTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(email='user@example.com', password='test-pass-12345')
		self.other_user = User.objects.create_user(email='other@example.com', password='test-pass-12345')
		self.notification = Notification.objects.create(
			recipient=self.user,
			notification_type=Notification.Type.ASSIGNMENT,
			title='A team update',
			message='Your lead shared feedback.',
		)
		self.other_notification = Notification.objects.create(
			recipient=self.other_user,
			notification_type=Notification.Type.SYSTEM,
			title='Private update',
			message='Only for another account.',
		)

	def test_inbox_only_shows_notifications_for_logged_in_user(self):
		self.client.force_login(self.user)

		response = self.client.get(reverse('notification-inbox'))

		self.assertEqual(response.status_code, 200)
		self.assertContains(response, self.notification.title)
		self.assertNotContains(response, self.other_notification.title)
		self.assertEqual(response.context['unread_count'], 1)

	def test_mark_read_updates_own_notification_and_logs_it(self):
		self.client.force_login(self.user)

		response = self.client.post(
			reverse('notification-read', args=(self.notification.pk,)),
			{'next': 'https://attacker.example/'},
		)

		self.assertRedirects(response, reverse('notification-inbox'))
		self.notification.refresh_from_db()
		self.assertIsNotNone(self.notification.read_at)
		self.assertTrue(ActivityLog.objects.filter(
			actor=self.user,
			action='notification.read',
			entity_id=str(self.notification.pk),
		).exists())

	def test_user_cannot_mark_another_users_notification_read(self):
		self.client.force_login(self.user)

		response = self.client.post(reverse('notification-read', args=(self.other_notification.pk,)))

		self.assertEqual(response.status_code, 404)
		self.other_notification.refresh_from_db()
		self.assertIsNone(self.other_notification.read_at)

	def test_reading_an_already_read_notification_is_idempotent(self):
		self.notification.read_at = timezone.now()
		self.notification.save(update_fields=('read_at',))
		self.client.force_login(self.user)

		response = self.client.post(reverse('notification-read', args=(self.notification.pk,)))

		self.assertRedirects(response, reverse('notification-inbox'))
		self.assertFalse(ActivityLog.objects.filter(
			actor=self.user,
			action='notification.read',
			entity_id=str(self.notification.pk),
		).exists())
