from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('settings_app', '0001_initial')]
    operations = [
        migrations.AddField('paymentconfiguration', 'stripe_enabled', models.BooleanField(default=False)),
        migrations.AddField('paymentconfiguration', 'publishable_key', models.CharField(max_length=255, blank=True)),
        migrations.AddField('paymentconfiguration', 'encrypted_api_key', models.TextField(blank=True, editable=False)),
        migrations.AddField('paymentconfiguration', 'encrypted_webhook_secret', models.TextField(blank=True, editable=False)),
        migrations.AddField('smtpconfiguration', 'username', models.CharField(max_length=255, blank=True)),
        migrations.AddField('smtpconfiguration', 'use_ssl', models.BooleanField(default=False)),
        migrations.AddField('smtpconfiguration', 'from_name', models.CharField(max_length=160, blank=True)),
        migrations.AddField('smtpconfiguration', 'reply_to', models.EmailField(blank=True, max_length=254)),
        migrations.AddField('smtpconfiguration', 'is_enabled', models.BooleanField(default=False)),
        migrations.AddField('smtpconfiguration', 'encrypted_password', models.TextField(blank=True, editable=False)),
    ]
