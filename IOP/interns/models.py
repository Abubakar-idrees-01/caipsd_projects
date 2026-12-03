import uuid

from django.conf import settings
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Q


class InternProfile(models.Model):
	class ExperienceLevel(models.TextChoices):
		BEGINNER = 'BEGINNER', 'Beginner'
		INTERMEDIATE = 'INTERMEDIATE', 'Intermediate'
		ADVANCED = 'ADVANCED', 'Advanced'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	user = models.OneToOneField(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='intern_profile')
	bio = models.TextField(blank=True)
	experience_level = models.CharField(max_length=15, choices=ExperienceLevel.choices, default=ExperienceLevel.BEGINNER)
	default_weekly_capacity = models.DecimalField(
		max_digits=5,
		decimal_places=2,
		default=20,
		validators=[MinValueValidator(0), MaxValueValidator(168)],
	)
	timezone = models.CharField(max_length=64, default='Asia/Karachi')
	interests = models.TextField(blank=True)

	def __str__(self):
		return f'Profile: {self.user}'


class Skill(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	name = models.CharField(max_length=100, unique=True)
	category = models.CharField(max_length=80, blank=True)
	is_active = models.BooleanField(default=True)

	class Meta:
		ordering = ('category', 'name')

	def __str__(self):
		return self.name


class InternSkill(models.Model):
	class VerificationStatus(models.TextChoices):
		SELF = 'SELF', 'Self-declared'
		VERIFIED = 'VERIFIED', 'Lead verified'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	intern = models.ForeignKey(InternProfile, on_delete=models.CASCADE, related_name='skills')
	skill = models.ForeignKey(Skill, on_delete=models.PROTECT, related_name='intern_skills')
	proficiency = models.PositiveSmallIntegerField(validators=[MinValueValidator(1), MaxValueValidator(5)])
	experience_months = models.PositiveSmallIntegerField(default=0)
	verification_status = models.CharField(
		max_length=10,
		choices=VerificationStatus.choices,
		default=VerificationStatus.SELF,
	)
	verified_by = models.ForeignKey(
		settings.AUTH_USER_MODEL,
		on_delete=models.SET_NULL,
		null=True,
		blank=True,
		related_name='verified_intern_skills',
	)
	verified_at = models.DateTimeField(null=True, blank=True)

	class Meta:
		ordering = ('skill__name',)
		constraints = [
			models.UniqueConstraint(fields=('intern', 'skill'), name='unique_intern_skill'),
			models.CheckConstraint(condition=Q(proficiency__gte=1, proficiency__lte=5), name='valid_intern_skill_proficiency'),
		]

	def __str__(self):
		return f'{self.intern.user}: {self.skill} ({self.proficiency}/5)'
