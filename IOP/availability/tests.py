from datetime import date, datetime, time, timezone
from decimal import Decimal
from zoneinfo import ZoneInfo

from django.test import TestCase, override_settings

from accounts.models import User
from availability.models import AvailabilityException, AvailabilitySlot, WeeklyCapacityOverride
from availability.services import get_availability_windows, get_capacity_hours, get_remaining_capacity_hours
from interns.models import InternProfile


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
