from django.db import migrations, models
import django.db.models.deletion


class Migration(migrations.Migration):
    dependencies = [('invoices','0004_invoice_delivery_and_review'),('contracts','0003_total_override')]
    operations = [
        migrations.AddField(model_name='invoice', name='source_contract', field=models.OneToOneField(
            to='contracts.contract', on_delete=django.db.models.deletion.PROTECT,
            null=True, blank=True, related_name='derived_invoice',
            help_text='Commercial document only. NEVER creates Billing.')),
    ]
