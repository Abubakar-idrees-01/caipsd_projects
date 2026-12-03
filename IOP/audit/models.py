import uuid

from django.conf import settings
from django.db import models


class ActivityLog(models.Model):
	id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
	actor = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True, related_name='activity_logs')
	action = models.CharField(max_length=80)
	entity_type = models.CharField(max_length=80)
	entity_id = models.CharField(max_length=64, blank=True)
	metadata = models.JSONField(default=dict, blank=True)
	created_at = models.DateTimeField(auto_now_add=True, db_index=True)

	class Meta:
		ordering = ('-created_at',)

	def __str__(self):
		return f'{self.action} · {self.entity_type} · {self.created_at:%Y-%m-%d %H:%M}'
