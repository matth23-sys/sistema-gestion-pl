from decimal import Decimal
import django.db.models.deletion
from django.db import migrations, models
import apps.contracts.models
import apps.documents.storage

class Migration(migrations.Migration):
    dependencies = [('contracts', '0001_initial'), ('invoices', '0001_initial'), ('documents', '0001_initial')]
    operations = [
        migrations.AddField(model_name='contract',name='source_invoice',field=models.ForeignKey(to='invoices.invoice',on_delete=django.db.models.deletion.PROTECT,related_name='contracts',null=True,blank=True)),
        migrations.AddField(model_name='contract',name='issued_on',field=models.DateField(null=True,blank=True)),
        migrations.AddField(model_name='contract',name='expires_on',field=models.DateField(null=True,blank=True)),
        migrations.AddField(model_name='contract',name='service_category',field=models.CharField(max_length=120,blank=True)),
        migrations.AddField(model_name='contract',name='work_included',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='special_instructions',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='start_date',field=models.DateField(null=True,blank=True)),
        migrations.AddField(model_name='contract',name='completion_date',field=models.DateField(null=True,blank=True)),
        migrations.AddField(model_name='contract',name='manufacturer',field=models.CharField(max_length=100,blank=True)),
        migrations.AddField(model_name='contract',name='product_specifications',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='workmanship_warranty',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='repair_warranty',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='manufacturer_warranty',field=models.TextField(blank=True)),
        migrations.AddField(model_name='contract',name='state_addendum',field=models.TextField(blank=True,help_text='Insert state-specific consumer notices and required cancellation forms reviewed by counsel before sending.')),
        migrations.AddField(model_name='contract',name='deposit_amount',field=models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
        migrations.AddField(model_name='contract',name='deposit_due',field=models.CharField(max_length=180,blank=True)),
        migrations.AddField(model_name='contract',name='final_payment_due',field=models.CharField(max_length=180,blank=True)),
        migrations.CreateModel(name='ContractPhoto', fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('file',models.ImageField(blank=True,storage=apps.documents.storage.DocumentStorage(),upload_to=apps.contracts.models.contract_photo_path)),
            ('original_name',models.CharField(max_length=255,blank=True)),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('contract',models.ForeignKey(to='contracts.contract',on_delete=django.db.models.deletion.CASCADE,related_name='photos')),
            ('source_document',models.ForeignKey(to='documents.estimatedocument',null=True,blank=True,on_delete=django.db.models.deletion.PROTECT)),
        ],options={'ordering':['pk']}),
    ]
