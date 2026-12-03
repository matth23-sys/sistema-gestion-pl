import decimal
import django.db.models.deletion
from django.core.validators import MinValueValidator
from django.conf import settings
from django.db import migrations, models
import apps.contracts.models
import apps.documents.storage


class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ('clients', '0001_initial'),
        ('estimates', '0004_estimate_review_link'),
        migrations.swappable_dependency(settings.AUTH_USER_MODEL),
    ]
    operations = [
        migrations.CreateModel(name='Contract', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('number', models.CharField(editable=False, max_length=35, unique=True)),
            ('title', models.CharField(max_length=200)),
            ('salesperson_name', models.CharField(blank=True, max_length=140)),
            ('status', models.CharField(max_length=20, default='draft', choices=[('draft','Draft'),('sent','Awaiting signature'),('changes_requested','Changes requested'),('signed','Signed'),('void','Voided')])),
            ('scope', models.TextField(blank=True)),
            ('exclusions', models.TextField(blank=True)),
            ('additional_work', models.TextField(blank=True, help_text='Additional work requires written authorization and pricing approval.')),
            ('payment_terms', models.TextField()),
            ('financing_terms', models.TextField(blank=True)),
            ('general_terms', models.TextField()),
            ('payment_method', models.CharField(max_length=20, default='check', choices=[('cash','Cash'),('check','Check'),('card','Card'),('financed','Financed'),('other','Other')])),
            ('card_fee_notice', models.TextField(blank=True, help_text='Only applicable if legally approved; no automatic surcharge.')),
            ('subtotal', models.DecimalField(max_digits=14, decimal_places=2, default=decimal.Decimal('0.00'))),
            ('discount_amount', models.DecimalField(max_digits=14, decimal_places=2, default=decimal.Decimal('0.00'))),
            ('tax_amount', models.DecimalField(max_digits=14, decimal_places=2, default=decimal.Decimal('0.00'))),
            ('total', models.DecimalField(max_digits=14, decimal_places=2, default=decimal.Decimal('0.00'))),
            ('created_at', models.DateTimeField(auto_now_add=True)),
            ('updated_at', models.DateTimeField(auto_now=True)),
            ('client', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contracts', to='clients.client')),
            ('property', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='contracts', to='clients.property')),
            ('source_estimate', models.ForeignKey(blank=True, null=True, on_delete=django.db.models.deletion.PROTECT, related_name='contracts', to='estimates.estimate')),
            ('created_by', models.ForeignKey(null=True, on_delete=django.db.models.deletion.SET_NULL, to=settings.AUTH_USER_MODEL)),
        ], options={'ordering':['-created_at']}),
        migrations.CreateModel(name='ContractLine', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('contract', models.ForeignKey(on_delete=django.db.models.deletion.CASCADE, related_name='lines', to='contracts.contract')),
            ('kind', models.CharField(max_length=10, default='item', choices=[('item','Item / Labor'),('material','Material')])),
            ('description', models.CharField(max_length=300)),
            ('notes', models.TextField(blank=True)),
            ('quantity', models.DecimalField(max_digits=12, decimal_places=2, default=decimal.Decimal('1.00'), validators=[MinValueValidator(decimal.Decimal('0.01'))])),
            ('unit', models.CharField(max_length=30, default='each')),
            ('unit_price', models.DecimalField(max_digits=12, decimal_places=2, validators=[MinValueValidator(decimal.Decimal('0.00'))])),
            ('sort_order', models.PositiveSmallIntegerField(default=0)),
        ], options={'ordering':['kind','sort_order','pk']}),
        migrations.CreateModel(name='ContractVersion', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('contract', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='versions', to='contracts.contract')),
            ('number', models.PositiveIntegerField()),
            ('snapshot', models.JSONField()),
            ('pdf', models.FileField(storage=apps.documents.storage.DocumentStorage(), upload_to=apps.contracts.models.contract_private_path)),
            ('pdf_sha256', models.CharField(max_length=64)),
            ('signed_pdf', models.FileField(blank=True, storage=apps.documents.storage.DocumentStorage(), upload_to=apps.contracts.models.contract_private_path)),
            ('signed_pdf_sha256', models.CharField(blank=True,max_length=64)),
            ('signer_name',models.CharField(blank=True,max_length=200)),
            ('signer_email',models.EmailField(blank=True,max_length=254)),
            ('signature_image',models.TextField(blank=True,help_text='Base64 PNG; access restricted to authorized personnel')),
            ('accepted_ip',models.GenericIPAddressField(blank=True,null=True)),
            ('accepted_user_agent',models.CharField(blank=True,max_length=500)),
            ('accepted_at',models.DateTimeField(blank=True,null=True)),
            ('consent_text',models.TextField(blank=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
        ],options={'ordering':['-number']}),
        migrations.CreateModel(name='ContractReviewLink', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('contract_version', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='review_links',to='contracts.contractversion')),
            ('token_digest', models.CharField(db_index=True,max_length=64,unique=True)),
            ('recipient_email',models.EmailField(max_length=254)),
            ('expires_at',models.DateTimeField()),
            ('is_active',models.BooleanField(default=False)),
            ('decision',models.CharField(blank=True,max_length=12,choices=[('signed','Signed'),('changes','Requested changes')])),
            ('change_request',models.TextField(blank=True)),
            ('responded_at',models.DateTimeField(blank=True,null=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
        ],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='ContractNotification', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('contract', models.ForeignKey(on_delete=django.db.models.deletion.PROTECT, related_name='notifications', to='contracts.contract')),
            ('event',models.CharField(max_length=35)),
            ('recipient',models.EmailField(max_length=254)),
            ('subject',models.CharField(max_length=255)),
            ('sent',models.BooleanField(default=False)),
            ('error',models.TextField(blank=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
        ],options={'ordering':['-created_at']}),
        migrations.AddConstraint(model_name='contractversion',constraint=models.UniqueConstraint(fields=('contract','number'),name='contract_version_number_unique')),
    ]
