from django.db import migrations, models
import apps.settings_app.storage
import decimal


class Migration(migrations.Migration):
    initial = True
    dependencies = []
    operations = [
        migrations.CreateModel(name='CompanyProfile', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('name', models.CharField(default='Pro Legacy Corp', max_length=180)),
            ('email', models.EmailField(blank=True, max_length=254)),
            ('phone', models.CharField(blank=True, max_length=40)),
            ('website', models.URLField(blank=True)),
            ('address', models.CharField(blank=True, max_length=250)),
            ('city', models.CharField(blank=True, max_length=100)),
            ('state', models.CharField(blank=True, max_length=2)),
            ('zip_code', models.CharField(blank=True, max_length=15)),
            ('logo', models.ImageField(blank=True, storage=apps.settings_app.storage.PrivateFileStorage(), upload_to='company/logos/')),
            ('signer_name', models.CharField(default='Luis Guaraca', max_length=140)),
            ('signer_title', models.CharField(blank=True, max_length=130)),
            ('signature', models.ImageField(blank=True, storage=apps.settings_app.storage.PrivateFileStorage(), upload_to='company/signatures/')),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ]),
        migrations.CreateModel(name='StateProfile', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('state', models.CharField(choices=[('NY', 'New York'), ('NJ', 'New Jersey'), ('CT', 'Connecticut')], max_length=2, unique=True)),
            ('license_number', models.CharField(blank=True, max_length=150)),
            ('license_expiration', models.DateField(blank=True, null=True)),
            ('license_document', models.FileField(blank=True, storage=apps.settings_app.storage.PrivateFileStorage(), upload_to='company/licenses/')),
            ('notes', models.TextField(blank=True)),
            ('contact_phone', models.CharField(blank=True, max_length=40)),
            ('contact_email', models.EmailField(blank=True, max_length=254)),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ]),
        migrations.CreateModel(name='PaymentConfiguration', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('stripe_mode', models.CharField(choices=[('test', 'Test'), ('live', 'Live')], default='test', max_length=4)),
            ('surcharge_percent', models.DecimalField(decimal_places=2, default=decimal.Decimal('2.90'), max_digits=5)),
            ('surcharge_enabled', models.BooleanField(default=False)),
            ('surcharge_policy', models.TextField(blank=True, help_text='Compliance approval record; does not enable charging.')),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ]),
        migrations.CreateModel(name='SMTPConfiguration', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('host', models.CharField(blank=True, max_length=255)),
            ('port', models.PositiveIntegerField(default=587)),
            ('use_tls', models.BooleanField(default=True)),
            ('from_email', models.EmailField(blank=True, max_length=254)),
            ('updated_at', models.DateTimeField(auto_now=True)),
        ]),
    ]
