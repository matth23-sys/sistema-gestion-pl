"""Contracts: versioned immutable legal snapshots and one-use customer signatures."""
import uuid
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from apps.documents.storage import DocumentStorage


def contract_private_path(instance, filename):
    return f'contracts/{instance.contract_id}/{uuid.uuid4().hex}.pdf'


class Contract(models.Model):
    STATUSES = [('draft','Draft'),('sent','Awaiting signature'),('changes_requested','Changes requested'),('signed','Signed'),('void','Voided')]
    number = models.CharField(max_length=35, unique=True, editable=False)
    source_invoice = models.ForeignKey('invoices.Invoice', null=True, blank=True, on_delete=models.PROTECT, related_name='contracts')
    issued_on = models.DateField(null=True, blank=True)
    expires_on = models.DateField(null=True, blank=True)
    service_category = models.CharField(max_length=120, blank=True)
    work_included = models.TextField(blank=True)
    special_instructions = models.TextField(blank=True)
    start_date = models.DateField(null=True, blank=True)
    completion_date = models.DateField(null=True, blank=True)
    manufacturer = models.CharField(max_length=100, blank=True)
    product_specifications = models.TextField(blank=True)
    workmanship_warranty = models.TextField(blank=True)
    repair_warranty = models.TextField(blank=True)
    manufacturer_warranty = models.TextField(blank=True)
    state_addendum = models.TextField(blank=True, help_text='Insert state-specific consumer notices and required cancellation forms reviewed by counsel before sending.')
    deposit_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    deposit_due = models.CharField(max_length=180, blank=True)
    final_payment_due = models.CharField(max_length=180, blank=True)
    source_estimate = models.ForeignKey('estimates.Estimate', null=True, blank=True, on_delete=models.PROTECT, related_name='contracts')
    client = models.ForeignKey('clients.Client', on_delete=models.PROTECT, related_name='contracts')
    property = models.ForeignKey('clients.Property', on_delete=models.PROTECT, related_name='contracts')
    title = models.CharField(max_length=200)
    salesperson_name = models.CharField(max_length=140, blank=True)
    status = models.CharField(max_length=20, choices=STATUSES, default='draft')
    scope = models.TextField(blank=True)
    exclusions = models.TextField(blank=True)
    additional_work = models.TextField(blank=True, help_text='Additional work requires written authorization and pricing approval.')
    payment_terms = models.TextField()
    financing_terms = models.TextField(blank=True)
    general_terms = models.TextField()
    payment_method = models.CharField(max_length=20, choices=[('cash','Cash'),('check','Check'),('card','Card'),('financed','Financed'),('other','Other')], default='check')
    card_fee_notice = models.TextField(blank=True, help_text='Only applicable if legally approved; no automatic surcharge.')
    subtotal = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    discount_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    total_override = models.DecimalField(max_digits=14,decimal_places=2,null=True,blank=True,help_text='Optional final contract amount; overrides calculated total without changing the source Invoice.')
    total = models.DecimalField(max_digits=14, decimal_places=2, default=Decimal('0.00'))
    created_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, on_delete=models.SET_NULL)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)
    class Meta:
        ordering = ['-created_at']
    def __str__(self):
        return self.number


class ContractYearSequence(models.Model):
    """One counter per calendar year. Old contract numbers are never rewritten."""
    year = models.PositiveSmallIntegerField(primary_key=True)
    last_value = models.PositiveIntegerField(default=0)


class ContractNumberSequence(models.Model):
    """One locked counter for new numeric contract numbers; signed history is unchanged."""
    last_value = models.PositiveBigIntegerField(default=0)


class ContractLine(models.Model):
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='lines')
    kind = models.CharField(max_length=10, choices=[('item','Item / Labor'),('material','Material')], default='item')
    description = models.CharField(max_length=300)
    notes = models.TextField(blank=True)
    quantity = models.DecimalField(max_digits=12, decimal_places=2, default=Decimal('1.00'), validators=[MinValueValidator(Decimal('0.01'))])
    unit = models.CharField(max_length=30, default='each')
    unit_price = models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(Decimal('0.00'))])
    sort_order = models.PositiveSmallIntegerField(default=0)
    class Meta:
        ordering = ['kind','sort_order','pk']
    @property
    def amount(self):
        return (self.quantity * self.unit_price).quantize(Decimal('0.01'))


class ContractVersion(models.Model):
    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name='versions')
    number = models.PositiveIntegerField()
    snapshot = models.JSONField()
    pdf = models.FileField(upload_to=contract_private_path, storage=DocumentStorage())
    pdf_sha256 = models.CharField(max_length=64)
    signed_pdf = models.FileField(upload_to=contract_private_path, storage=DocumentStorage(), blank=True)
    signed_pdf_sha256 = models.CharField(max_length=64, blank=True)
    signer_name = models.CharField(max_length=200, blank=True)
    signer_email = models.EmailField(blank=True)
    signature_image = models.TextField(blank=True, help_text='Base64 PNG; access restricted to authorized personnel')
    accepted_ip = models.GenericIPAddressField(null=True, blank=True)
    accepted_user_agent = models.CharField(max_length=500, blank=True)
    accepted_at = models.DateTimeField(null=True, blank=True)
    consent_text = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-number']
        constraints = [models.UniqueConstraint(fields=['contract','number'], name='contract_version_number_unique')]


class ContractReviewLink(models.Model):
    contract_version = models.ForeignKey(ContractVersion, on_delete=models.PROTECT, related_name='review_links')
    token_digest = models.CharField(max_length=64, unique=True, db_index=True)
    recipient_email = models.EmailField()
    expires_at = models.DateTimeField()
    is_active = models.BooleanField(default=False)
    decision = models.CharField(max_length=12, choices=[('signed','Signed'),('changes','Requested changes')], blank=True)
    change_request = models.TextField(blank=True)
    responded_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-created_at']


class ContractNotification(models.Model):
    contract = models.ForeignKey(Contract, on_delete=models.PROTECT, related_name='notifications')
    event = models.CharField(max_length=35)
    recipient = models.EmailField()
    subject = models.CharField(max_length=255)
    sent = models.BooleanField(default=False)
    error = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['-created_at']


def contract_photo_path(instance, filename):
    return f'contracts/{instance.contract_id}/photos/{uuid.uuid4().hex}.jpg'

class ContractPhoto(models.Model):
    contract = models.ForeignKey(Contract, on_delete=models.CASCADE, related_name='photos')
    source_document = models.ForeignKey('documents.EstimateDocument', null=True, blank=True, on_delete=models.PROTECT)
    file = models.ImageField(upload_to=contract_photo_path, storage=DocumentStorage(), blank=True)
    original_name = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    class Meta:
        ordering = ['pk']
