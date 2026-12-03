from decimal import Decimal
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion
import apps.documents.storage


class Migration(migrations.Migration):
    dependencies = [
        ('invoices', '0003_invoice_photos'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.AddField(model_name='invoice', name='card_surcharge_percent', field=models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'))),
        migrations.AlterField(model_name='invoice', name='status', field=models.CharField(max_length=20, choices=[('draft','Draft'),('sent','Sent / Awaiting approval'),('changes_requested','Changes requested'),('accepted','Customer approved'),('issued','Issued'),('partially_paid','Partially paid'),('paid','Paid'),('void','Void')], default='draft')),
        migrations.CreateModel(name='InvoiceDocument', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('version', models.PositiveIntegerField()),
            ('file', models.FileField(upload_to='invoices/snapshots/', storage=apps.documents.storage.DocumentStorage())),
            ('sha256', models.CharField(max_length=64)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('invoice', models.ForeignKey(to='invoices.invoice', related_name='pdf_versions', on_delete=django.db.models.deletion.PROTECT)),
        ], options={'ordering':['-version']}),
        migrations.AddConstraint(model_name='invoicedocument', constraint=models.UniqueConstraint(fields=('invoice','version'), name='invoice_pdf_version_unique')),
        migrations.CreateModel(name='InvoiceReviewLink', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('token_digest', models.CharField(max_length=64, unique=True, db_index=True)),
            ('recipient_email', models.EmailField()),
            ('expires_at', models.DateTimeField()),
            ('is_active', models.BooleanField(default=False)),
            ('decision', models.CharField(max_length=20, blank=True, choices=[('approved','Approved'),('changes','Changes requested')])),
            ('change_request', models.TextField(blank=True)),
            ('responded_at', models.DateTimeField(null=True, blank=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('document', models.ForeignKey(to='invoices.invoicedocument', related_name='review_links', on_delete=django.db.models.deletion.PROTECT)),
            ('invoice', models.ForeignKey(to='invoices.invoice', related_name='review_links', on_delete=django.db.models.deletion.PROTECT)),
        ], options={'ordering':['-created_at']}),
        migrations.CreateModel(name='InvoiceDelivery', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('recipient', models.EmailField()),
            ('status', models.CharField(max_length=10, choices=[('sent','Sent'),('failed','Failed')])),
            ('error', models.TextField(blank=True)),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('invoice', models.ForeignKey(to='invoices.invoice', related_name='deliveries', on_delete=django.db.models.deletion.PROTECT)),
            ('sent_by', models.ForeignKey(to=settings.AUTH_USER_MODEL, null=True, on_delete=django.db.models.deletion.SET_NULL)),
        ], options={'ordering':['-created_at']}),
    ]
