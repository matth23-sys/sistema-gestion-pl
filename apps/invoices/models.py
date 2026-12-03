"""Invoices: approved Estimate linkage, PDF versions and customer review.
Payment capture and Stripe checkout remain separate from document approval.
"""
from django.db import models
from django.conf import settings
from django.core.validators import MinValueValidator
from decimal import Decimal
from builtins import property as python_property
from django.utils import timezone

class Invoice(models.Model):
    STATUSES = [('draft','Draft'),('sent','Sent / Awaiting approval'),('changes_requested','Changes requested'),('accepted','Customer approved'),('issued','Issued'),('partially_paid','Partially paid'),('paid','Paid'),('void','Void')]
    number = models.CharField(max_length=35, unique=True)
    source_estimate = models.OneToOneField('estimates.Estimate', on_delete=models.PROTECT, related_name='converted_invoice', null=True, blank=True)
    source_contract = models.OneToOneField('contracts.Contract', on_delete=models.PROTECT, related_name='derived_invoice', null=True, blank=True, help_text='Commercial document only. NEVER creates Billing.')
    approved_pdf = models.ForeignKey('documents.EstimateDocument', on_delete=models.PROTECT, related_name='invoices_from_approval', null=True, blank=True)
    client = models.ForeignKey('clients.Client', on_delete=models.PROTECT, related_name='invoices')
    property = models.ForeignKey('clients.Property', on_delete=models.PROTECT, related_name='invoices')
    title = models.CharField(max_length=200, blank=True)
    date = models.DateField(default=timezone.localdate)
    valid_until = models.DateField(null=True, blank=True)
    terms = models.TextField(blank=True)
    discount_percent = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal('0.00'))
    card_surcharge_percent = models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))
    tax_percent = models.DecimalField(max_digits=6, decimal_places=3, default=Decimal('0.00'))
    scope = models.TextField(blank=True)
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    payment_method = models.CharField(max_length=20, choices=[('cash','Cash'),('check','Check'),('card','Card'),('financed','Financed'),('other','Other')], default='check')
    status = models.CharField(max_length=20, choices=STATUSES, default='draft')
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    source_approved_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at']

    @python_property
    def card_fee(self):
        from apps.estimates.pricing import surcharge
        if not self.card_surcharge_percent:
            return Decimal('0.00')
        lines = list(self.lines.all())
        if not lines and self.source_estimate_id:
            return self.source_estimate.card_fee
        subtotal = sum((line.amount for line in lines), Decimal('0.00'))
        base = max(Decimal('0.00'), subtotal - self.discount_amount) + self.tax_amount
        return surcharge(base, self.payment_method, self.property.state, self.card_surcharge_percent)

    def __str__(self):
        return self.number


class InvoiceLine(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='lines')
    kind = models.CharField(max_length=10, choices=[('item', 'Item / Labor'), ('material', 'Material')], default='item')
    description = models.CharField(max_length=300)
    notes = models.TextField(blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1.00'), validators=[MinValueValidator(Decimal('0.01'))])
    unit = models.CharField(max_length=30, default='each')
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('0.00'), validators=[MinValueValidator(Decimal('0.00'))])
    sort_order = models.PositiveSmallIntegerField(default=0)

    class Meta:
        ordering = ['kind', 'sort_order', 'pk']

    @property
    def amount(self):
        return (self.quantity * self.unit_price).quantize(Decimal('0.01'))


def invoice_photo_path(instance, filename):
    import uuid
    return f'invoices/{instance.invoice_id}/photos/{uuid.uuid4().hex}.jpg'


class InvoicePhoto(models.Model):
    """Private photographs owned by a manually created Invoice Draft."""
    from apps.documents.storage import DocumentStorage
    invoice = models.ForeignKey(Invoice, on_delete=models.CASCADE, related_name='photos')
    file = models.ImageField(upload_to=invoice_photo_path, storage=DocumentStorage())
    original_name = models.CharField(max_length=255)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['pk']


class InvoiceDocument(models.Model):
    from apps.documents.storage import DocumentStorage
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name='pdf_versions')
    version = models.PositiveIntegerField()
    file = models.FileField(upload_to='invoices/snapshots/', storage=DocumentStorage())
    sha256 = models.CharField(max_length=64)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['invoice', 'version'], name='invoice_pdf_version_unique')]
        ordering = ['-version']


class InvoiceReviewLink(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name='review_links')
    document = models.ForeignKey(InvoiceDocument, on_delete=models.PROTECT, related_name='review_links')
    token_digest = models.CharField(max_length=64, unique=True, db_index=True)
    recipient_email = models.EmailField()
    expires_at = models.DateTimeField()
    is_active = models.BooleanField(default=False)
    decision = models.CharField(max_length=20, blank=True, choices=[('approved','Approved'), ('changes','Changes requested')])
    change_request = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']


class InvoiceDelivery(models.Model):
    invoice = models.ForeignKey(Invoice, on_delete=models.PROTECT, related_name='deliveries')
    recipient = models.EmailField()
    status = models.CharField(max_length=10, choices=[('sent','Sent'),('failed','Failed')])
    error = models.TextField(blank=True)
    sent_by = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-created_at']
