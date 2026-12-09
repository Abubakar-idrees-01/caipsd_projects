from datetime import date, datetime, time, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings
from django.urls import reverse

from accounts.models import User
from audit.models import ActivityLog
from availability.models import AvailabilityException, AvailabilitySlot, WeeklyCapacityOverride
from availability.services import get_availability_windows, get_capacity_hours, get_remaining_capacity_hours
from interns.models import InternProfile
from teams.models import Team, TeamMembership


class AvailabilityServiceTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(email='intern@example.com', password='test-pass-12345')
		self.profile = InternProfile.objects.create(user=self.user, timezone='America/New_York', default_weekly_capacity=12)

	def test_multiple_slots_expand_in_intern_timezone(self):
		AvailabilitySlot.objects.create(intern=self.profile, weekday=0, start_time=time(9), end_time=time(12))
		AvailabilitySlot.objects.create(intern=self.profile, weekday=0, start_time=time(13), end_time=time(16))

		windows = get_availability_windows(self.profile, date(2026, 3, 2))

		self.assertEqual(len(windows), 2)
		self.assertEqual(windows[0].start_at, datetime(2026, 3, 2, 14, tzinfo=timezone.utc))
		self.assertEqual(windows[1].start_at, datetime(2026, 3, 2, 18, tzinfo=timezone.utc))

	def test_unavailable_exception_splits_slot_and_extra_time_is_added(self):
		AvailabilitySlot.objects.create(intern=self.profile, weekday=0, start_time=time(9), end_time=time(17))
		local_tz = ZoneInfo(self.profile.timezone)
		AvailabilityException.objects.create(
			intern=self.profile,
			start_at=datetime(2026, 3, 2, 12, tzinfo=local_tz).astimezone(timezone.utc),
			end_at=datetime(2026, 3, 2, 13, tzinfo=local_tz).astimezone(timezone.utc),
			exception_type=AvailabilityException.ExceptionType.UNAVAILABLE,
			reason='Appointment',
		)
		AvailabilityException.objects.create(
			intern=self.profile,
			start_at=datetime(2026, 3, 3, 18, tzinfo=local_tz).astimezone(timezone.utc),
			end_at=datetime(2026, 3, 3, 20, tzinfo=local_tz).astimezone(timezone.utc),
			exception_type=AvailabilityException.ExceptionType.EXTRA,
		)

		windows = get_availability_windows(self.profile, date(2026, 3, 2))

		self.assertEqual([window.duration_hours for window in windows], [Decimal('3.0'), Decimal('4.0'), Decimal('2.0')])

	def test_week_windows_respect_daylight_saving_offset(self):
		AvailabilitySlot.objects.create(intern=self.profile, weekday=6, start_time=time(9), end_time=time(11))

		before_dst = get_availability_windows(self.profile, date(2026, 2, 23))[0]
		after_dst = get_availability_windows(self.profile, date(2026, 3, 9))[0]

		self.assertEqual(before_dst.start_at.hour, 14)
		self.assertEqual(after_dst.start_at.hour, 13)
		self.assertEqual(before_dst.duration_hours, Decimal('2.0'))
		self.assertEqual(after_dst.duration_hours, Decimal('2.0'))

	@override_settings(INTERN_MAX_WEEKLY_CAPACITY_HOURS='20')
	def test_override_and_remaining_capacity_obey_global_cap(self):
		WeeklyCapacityOverride.objects.create(
			intern=self.profile,
			week_start=date(2026, 3, 2),
			maximum_hours=24,
		)

		self.assertEqual(get_capacity_hours(self.profile, date(2026, 3, 2)), Decimal('20'))
		self.assertEqual(get_remaining_capacity_hours(self.profile, date(2026, 3, 2), Decimal('7.5')), Decimal('12.5'))

	def test_capacity_requires_monday_week_start(self):
		with self.assertRaisesMessage(ValueError, 'week_start must be a Monday.'):
			get_capacity_hours(self.profile, date(2026, 3, 3))


class AvailabilitySelfServiceTests(TestCase):
	def setUp(self):
		self.user = User.objects.create_user(email='availability@example.com', password='test-pass-12345')
		self.team = Team.objects.create(name='Availability Team')
		TeamMembership.objects.create(user=self.user, team=self.team, role=TeamMembership.Role.INTERN)
		self.profile = InternProfile.objects.create(user=self.user, timezone='Asia/Karachi')

	def test_intern_can_add_multiple_weekly_slots(self):
		self.client.force_login(self.user)
		response = self.client.post(reverse('intern-availability'), {
			'action': 'save-recurring',
			'slots-TOTAL_FORMS': '4',
			'slots-INITIAL_FORMS': '0',
			'slots-MIN_NUM_FORMS': '0',
			'slots-MAX_NUM_FORMS': '1000',
			'slots-0-weekday': '0',
			'slots-0-start_time': '09:00',
			'slots-0-end_time': '12:00',
			'slots-0-is_active': 'on',
			'slots-1-weekday': '0',
			'slots-1-start_time': '13:00',
			'slots-1-end_time': '16:00',
			'slots-1-is_active': 'on',
		})

		self.assertEqual(response.status_code, 302, {
			'formset': response.context['slots_formset'].errors,
			'non_form': response.context['slots_formset'].non_form_errors(),
		})
		self.assertEqual(response.url, reverse('intern-availability'))
		self.assertEqual(self.profile.availability_slots.filter(is_active=True).count(), 2)
		self.assertTrue(ActivityLog.objects.filter(actor=self.user, action='intern.availability_updated').exists())

	def test_overlapping_weekday_slots_are_rejected(self):
		self.client.force_login(self.user)
		response = self.client.post(reverse('intern-availability'), {
			'action': 'save-recurring',
			'slots-TOTAL_FORMS': '4',
			'slots-INITIAL_FORMS': '0',
			'slots-MIN_NUM_FORMS': '0',
			'slots-MAX_NUM_FORMS': '1000',
			'slots-0-weekday': '1',
			'slots-0-start_time': '09:00',
			'slots-0-end_time': '13:00',
			'slots-0-is_active': 'on',
			'slots-1-weekday': '1',
			'slots-1-start_time': '12:00',
			'slots-1-end_time': '16:00',
			'slots-1-is_active': 'on',
		})

		self.assertEqual(response.status_code, 200)
		self.assertIn(
			'cannot overlap',
			str(response.context['slots_formset'].non_form_errors()).lower(),
		)
		self.assertEqual(self.profile.availability_slots.count(), 0)

	def test_intern_can_add_date_exception_and_monday_capacity_override(self):
		self.client.force_login(self.user)
		exception_response = self.client.post(reverse('intern-availability'), {
			'action': 'add-exception',
			'start_at': '2026-12-10T09:00',
			'end_at': '2026-12-10T12:00',
			'exception_type': AvailabilityException.ExceptionType.UNAVAILABLE,
			'reason': 'Exam',
		})
		self.assertRedirects(exception_response, reverse('intern-availability'))
		self.assertEqual(self.profile.availability_exceptions.count(), 1)

		override_response = self.client.post(reverse('intern-availability'), {
			'action': 'add-override',
			'week_start': '2026-12-14',
			'maximum_hours': '8',
			'reason': 'Final exams',
		})
		self.assertRedirects(override_response, reverse('intern-availability'))
		self.assertEqual(self.profile.capacity_overrides.get().maximum_hours, 8)

	def test_lead_cannot_edit_an_intern_availability_page(self):
		lead = User.objects.create_user(email='lead@example.com', password='test-pass-12345')
		TeamMembership.objects.create(user=lead, team=self.team, role=TeamMembership.Role.LEAD)
		self.client.force_login(lead)
		self.assertEqual(self.client.get(reverse('intern-availability')).status_code, 403)
