import uuid

from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q

from interns.models import InternProfile


class AvailabilitySlot(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	intern = models.ForeignKey(InternProfile, on_delete=models.CASCADE, related_name='availability_slots')
	weekday = models.PositiveSmallIntegerField(validators=[MinValueValidator(0), MaxValueValidator(6)])
	start_time = models.TimeField()
	end_time = models.TimeField()
	effective_from = models.DateField(null=True, blank=True)
	effective_until = models.DateField(null=True, blank=True)
	is_active = models.BooleanField(default=True)

	class Meta:
		ordering = ('weekday', 'start_time')
		constraints = [
			models.CheckConstraint(condition=Q(weekday__gte=0, weekday__lte=6), name='valid_availability_weekday'),
			models.CheckConstraint(condition=Q(start_time__lt=models.F('end_time')), name='valid_availability_slot_range'),
			models.CheckConstraint(
				condition=Q(effective_until__isnull=True) | Q(effective_from__isnull=True) | Q(effective_until__gte=models.F('effective_from')),
				name='valid_availability_effective_dates',
			),
		]

	def __str__(self):
		return f'{self.intern.user} · {self.get_weekday_display()} {self.start_time}-{self.end_time}'

	def get_weekday_display(self):
		import calendar

		return calendar.day_name[self.weekday]


class AvailabilityException(models.Model):
	class ExceptionType(models.TextChoices):
		UNAVAILABLE = 'UNAVAILABLE', 'Unavailable'
		EXTRA = 'EXTRA', 'Extra availability'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	intern = models.ForeignKey(InternProfile, on_delete=models.CASCADE, related_name='availability_exceptions')
	start_at = models.DateTimeField()
	end_at = models.DateTimeField()
	exception_type = models.CharField(max_length=12, choices=ExceptionType.choices)
	reason = models.CharField(max_length=240, blank=True)

	class Meta:
		ordering = ('start_at',)
		constraints = [
			models.CheckConstraint(condition=Q(start_at__lt=models.F('end_at')), name='valid_availability_exception_range'),
		]

	def __str__(self):
		return f'{self.intern.user} · {self.get_exception_type_display()}'


class WeeklyCapacityOverride(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	intern = models.ForeignKey(InternProfile, on_delete=models.CASCADE, related_name='capacity_overrides')
	week_start = models.DateField(help_text='Monday of the affected week.')
	maximum_hours = models.DecimalField(
		max_digits=5,
		decimal_places=2,
		validators=[MinValueValidator(0), MaxValueValidator(168)],
	)
	reason = models.CharField(max_length=240, blank=True)

	class Meta:
		ordering = ('week_start',)
		constraints = [
			models.UniqueConstraint(fields=('intern', 'week_start'), name='unique_intern_weekly_capacity_override'),
			models.CheckConstraint(condition=Q(maximum_hours__gte=0), name='nonnegative_weekly_capacity_override'),
			models.CheckConstraint(condition=Q(week_start__week_day=2), name='weekly_capacity_starts_monday'),
		]

	def __str__(self):
		return f'{self.intern.user} · week of {self.week_start}: {self.maximum_hours}h'
