# Additive phase-4 migration: no existing Contract, Invoice or Client records are changed.
import uuid
from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
from django.core.validators import MinValueValidator
import django.db.models.deletion
import apps.documents.storage
import apps.billing.models


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ('contracts', '0003_total_override'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(name='BillingAccount',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('agreed_total',models.DecimalField(decimal_places=2,max_digits=14,validators=[MinValueValidator(Decimal('0.00'))])),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('updated_at',models.DateTimeField(auto_now=True)),
            ('contract',models.OneToOneField(to='contracts.contract',related_name='billing_account',on_delete=django.db.models.deletion.PROTECT)),
            ('created_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,null=True,on_delete=django.db.models.deletion.SET_NULL)),
        ]),
        migrations.CreateModel(name='BillingInstallment',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('kind',models.CharField(max_length=12,choices=[('initial','Initial payment'),('final','Final payment')])),
            ('amount',models.DecimalField(decimal_places=2,max_digits=14,validators=[MinValueValidator(Decimal('0.00'))])),
            ('due_date',models.DateField()),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('account',models.ForeignKey(to='billing.billingaccount',related_name='installments',on_delete=django.db.models.deletion.PROTECT)),
        ],options={'ordering':['due_date','pk']}),
        migrations.AddConstraint(model_name='billinginstallment',constraint=models.UniqueConstraint(fields=['account','kind'],name='billing_unique_installment_kind')),
        migrations.CreateModel(name='BillingPayment',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('amount',models.DecimalField(max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal('0.01'))])),
            ('base_amount',models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
            ('surcharge_amount',models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
            ('processor_fee',models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
            ('processor_fee_reconciled',models.BooleanField(default=False)),
            ('method',models.CharField(max_length=16,choices=[('cash','Cash'),('check','Check'),('zelle','Zelle'),('financing','Financing company disbursement'),('stripe','Card / Stripe')])),
            ('status',models.CharField(max_length=12,default='pending',choices=[('pending','Pending'),('confirmed','Confirmed'),('failed','Failed'),('expired','Expired')])),
            ('reference',models.CharField(max_length=140,blank=True)),
            ('notes',models.TextField(blank=True)),
            ('proof',models.FileField(blank=True,storage=apps.documents.storage.DocumentStorage(),upload_to=apps.billing.models.payment_private_path)),
            ('original_proof_name',models.CharField(max_length=255,blank=True)),
            ('confirmed_at',models.DateTimeField(null=True,blank=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('request_key',models.UUIDField(default=uuid.uuid4,unique=True,editable=False)),
            ('stripe_session_id',models.CharField(max_length=255,blank=True,null=True,unique=True)),
            ('stripe_payment_intent_id',models.CharField(max_length=255,blank=True,null=True,unique=True)),
            ('stripe_checkout_url',models.URLField(max_length=2048,blank=True)),
            ('checkout_expires_at',models.DateTimeField(null=True,blank=True)),
            ('account',models.ForeignKey(to='billing.billingaccount',related_name='payments',on_delete=django.db.models.deletion.PROTECT)),
            ('installment',models.ForeignKey(to='billing.billinginstallment',related_name='payments',on_delete=django.db.models.deletion.PROTECT)),
            ('created_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL)),
        ],options={'ordering':['-created_at','-pk']}),
        migrations.AddConstraint(model_name='billingpayment',constraint=models.UniqueConstraint(fields=['account','method','reference'],condition=models.Q(method__in=['check','zelle','financing']) & ~models.Q(reference=''),name='billing_manual_payment_ref_unique')),
        migrations.CreateModel(name='BillingRefund',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('amount',models.DecimalField(max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal('0.01'))])),
            ('status',models.CharField(max_length=12,default='pending',choices=[('pending','Pending'),('succeeded','Succeeded'),('failed','Failed')])),
            ('reason',models.TextField()),
            ('stripe_refund_id',models.CharField(max_length=255,blank=True,null=True,unique=True)),
            ('request_key',models.UUIDField(default=uuid.uuid4,unique=True,editable=False)),
            ('processed_at',models.DateTimeField(blank=True,null=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('payment',models.ForeignKey(to='billing.billingpayment',related_name='refunds',on_delete=django.db.models.deletion.PROTECT)),
            ('created_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,blank=True,null=True,on_delete=django.db.models.deletion.SET_NULL)),
        ]),
        migrations.CreateModel(name='BillingAdjustment',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('amount_delta',models.DecimalField(max_digits=14,decimal_places=2)),
            ('reason',models.TextField()),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('account',models.ForeignKey(to='billing.billingaccount',related_name='adjustments',on_delete=django.db.models.deletion.PROTECT)),
            ('approved_by',models.ForeignKey(to=settings.AUTH_USER_MODEL,null=True,on_delete=django.db.models.deletion.SET_NULL)),
        ]),
        migrations.CreateModel(name='StripeWebhookEvent',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('event_id',models.CharField(max_length=255,unique=True)),
            ('event_type',models.CharField(max_length=100)),
            ('processed_at',models.DateTimeField(auto_now_add=True)),
        ]),
        migrations.CreateModel(name='BillingReminder',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('destination',models.EmailField(max_length=254)),
            ('event_key',models.CharField(max_length=100)),
            ('status',models.CharField(max_length=12,default='pending',choices=[('pending','Pending'),('sending','Sending'),('sent','Sent'),('failed','Failed')])),
            ('error',models.CharField(max_length=300,blank=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('sent_at',models.DateTimeField(blank=True,null=True)),
            ('reserved_at',models.DateTimeField(blank=True,null=True)),
            ('account',models.ForeignKey(to='billing.billingaccount',related_name='reminders',on_delete=django.db.models.deletion.PROTECT)),
            ('installment',models.ForeignKey(to='billing.billinginstallment',blank=True,null=True,on_delete=django.db.models.deletion.PROTECT)),
        ]),
        migrations.AddConstraint(model_name='billingreminder',constraint=models.UniqueConstraint(fields=['account','destination','event_key'],name='billing_reminder_unique_destination_event')),
        migrations.CreateModel(name='FinancingPlan',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('lender_name',models.CharField(max_length=180)),
            ('lender_reference',models.CharField(max_length=150,blank=True)),
            ('financed_amount',models.DecimalField(max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal('0.01'))])),
            ('term_months',models.PositiveIntegerField(validators=[MinValueValidator(1)])),
            ('start_date',models.DateField()),
            ('reminder_days_before',models.PositiveSmallIntegerField(default=3)),
            ('notes',models.TextField(blank=True)),
            ('status',models.CharField(max_length=20,default='pending',choices=[('pending','Pending lender approval'),('active','Active'),('completed','Completed'),('cancelled','Cancelled')])),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('contract',models.OneToOneField(to='contracts.contract',related_name='financing_plan',on_delete=django.db.models.deletion.PROTECT)),
        ]),
        migrations.CreateModel(name='FinancingInstallment',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('due_date',models.DateField()),
            ('amount',models.DecimalField(max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal('0.01'))])),
            ('reference',models.CharField(max_length=120,blank=True)),
            ('paid_to_lender',models.BooleanField(default=False)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('plan',models.ForeignKey(to='billing.financingplan',related_name='installments',on_delete=django.db.models.deletion.CASCADE)),
        ],options={'ordering':['due_date','pk']}),
        migrations.CreateModel(name='FinancingReminder',fields=[
            ('id',models.BigAutoField(primary_key=True,serialize=False)),
            ('destination',models.EmailField(max_length=254)),
            ('event_key',models.CharField(max_length=100)),
            ('status',models.CharField(max_length=12,default='pending',choices=[('pending','Pending'),('sending','Sending'),('sent','Sent'),('failed','Failed')])),
            ('error',models.CharField(max_length=300,blank=True)),
            ('sent_at',models.DateTimeField(blank=True,null=True)),
            ('reserved_at',models.DateTimeField(blank=True,null=True)),
            ('installment',models.ForeignKey(to='billing.financinginstallment',related_name='reminders',on_delete=django.db.models.deletion.PROTECT)),
        ]),
        migrations.AddConstraint(model_name='financingreminder',constraint=models.UniqueConstraint(fields=['installment','destination','event_key'],name='financing_reminder_unique')),
    ]
