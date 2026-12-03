from django.db import migrations, models

class Migration(migrations.Migration):
    dependencies = [('settings_app', '0002_provider_credentials')]
    operations = [migrations.AlterField(model_name='companyprofile', name='website', field=models.CharField(max_length=253, blank=True, help_text='Domain or website address, for example roofingprolegacycorp.com'))]
