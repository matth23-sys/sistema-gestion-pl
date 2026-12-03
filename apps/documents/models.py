import uuid
from django.db import models
from django.conf import settings
from .storage import DocumentStorage


def document_path(instance, filename):
    ext = filename.rsplit('.', 1)[-1].lower() if '.' in filename else 'bin'
    ext = ext if ext in ('pdf','jpg','jpeg','png','webp','txt') else 'bin'
    return f'estimates/{instance.estimate_id}/{uuid.uuid4().hex}.{ext}'


class EstimateDocument(models.Model):
    KINDS = [('pdf','Estimate PDF'),('photo','Work photo'),('attachment','Attachment')]
    estimate = models.ForeignKey('estimates.Estimate', on_delete=models.PROTECT, related_name='documents')
    kind = models.CharField(max_length=12, choices=KINDS)
    file = models.FileField(upload_to=document_path, storage=DocumentStorage())
    original_name = models.CharField(max_length=255)
    version = models.PositiveIntegerField(default=1)
    uploaded_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
        constraints = [models.UniqueConstraint(fields=['estimate','kind','version'], condition=models.Q(kind='pdf'), name='unique_estimate_pdf_version')]
