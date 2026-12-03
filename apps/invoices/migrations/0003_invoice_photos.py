import django.db.models.deletion
from django.db import migrations, models
from decimal import Decimal
from django.utils import timezone
import apps.invoices.models
import apps.documents.storage


class Migration(migrations.Migration):
    dependencies = [('invoices', '0002_manual_invoices')]

    operations = [
        migrations.AddField(model_name='invoice', name='date', field=models.DateField(default=timezone.localdate)),
        migrations.AddField(model_name='invoice', name='valid_until', field=models.DateField(null=True,blank=True)),
        migrations.AddField(model_name='invoice', name='terms', field=models.TextField(blank=True)),
        migrations.AddField(model_name='invoice', name='discount_percent', field=models.DecimalField(max_digits=6,decimal_places=3,default=Decimal('0.00'))),
        migrations.AddField(model_name='invoice', name='tax_percent', field=models.DecimalField(max_digits=6,decimal_places=3,default=Decimal('0.00'))),
        migrations.CreateModel(
            name='InvoicePhoto',
            fields=[
                ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
                ('file', models.ImageField(upload_to=apps.invoices.models.invoice_photo_path, storage=apps.documents.storage.DocumentStorage())),
                ('original_name', models.CharField(max_length=255)),
                ('created_at', models.DateTimeField(auto_now_add=True)),
                ('invoice', models.ForeignKey(to='invoices.invoice', on_delete=django.db.models.deletion.CASCADE, related_name='photos')),
            ],
            options={'ordering': ['pk']},
        ),
    ]
