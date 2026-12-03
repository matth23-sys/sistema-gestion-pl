from django.conf import settings
from django.db import models


class ActivityEvent(models.Model):
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)
    actor = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL, related_name='audit_events')
    action = models.CharField(max_length=90, db_index=True)
    target_type = models.CharField(max_length=90, blank=True)
    target_id = models.CharField(max_length=80, blank=True)
    summary = models.CharField(max_length=400, blank=True)
    metadata = models.JSONField(default=dict, blank=True)
    ip_address = models.GenericIPAddressField(null=True, blank=True)
    success = models.BooleanField(default=True)

    class Meta:
        ordering = ('-created_at',)
        indexes = [models.Index(fields=('target_type', 'target_id'), name='audit_target_idx')]

    def __str__(self):
        return f'{self.created_at} {self.action}'
