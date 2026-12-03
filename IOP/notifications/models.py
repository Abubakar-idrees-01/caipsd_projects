import uuid

from django.conf import settings
from django.db import models


class Notification(models.Model):
	class Type(models.TextChoices):
		OFFER = 'OFFER', 'Assignment offer'
		ASSIGNMENT = 'ASSIGNMENT', 'Assignment update'
		DEADLINE = 'DEADLINE', 'Deadline reminder'
		AVAILABILITY = 'AVAILABILITY', 'Availability update'
		SYSTEM = 'SYSTEM', 'System notice'

	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	recipient = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='notifications')
	notification_type = models.CharField(max_length=12, choices=Type.choices, default=Type.SYSTEM)
	title = models.CharField(max_length=180)
	message = models.TextField()
	read_at = models.DateTimeField(null=True, blank=True)
	created_at = models.DateTimeField(auto_now_add=True)

	class Meta:
		ordering = ('-created_at',)
		indexes = [models.Index(fields=('recipient', 'read_at', '-created_at'))]

	def __str__(self):
		return f'{self.recipient}: {self.title}'
