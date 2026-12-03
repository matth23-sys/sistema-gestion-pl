import uuid
from django.conf import settings
from django.db import models

class ReviewRequest(models.Model):
    request_key = models.UUIDField(default=uuid.uuid4, unique=True, editable=False)
    client = models.ForeignKey('clients.Client', on_delete=models.PROTECT, related_name='review_requests')
    sender = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    recipient = models.EmailField()
    subject = models.CharField(max_length=180)
    status = models.CharField(max_length=12, choices=[('sending','Sending'),('sent','Sent'),('failed','Failed')], default='sending')
    photo_count = models.PositiveSmallIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    class Meta:
        ordering = ['-created_at']
