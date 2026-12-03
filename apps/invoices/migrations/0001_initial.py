from django.db import migrations, models
import django.db.models.deletion
from decimal import Decimal
from django.core.validators import MinValueValidator

class Migration(migrations.Migration):
    initial = True
    dependencies = [
        ('clients', '0001_initial'),
        ('estimates', '0004_estimate_review_link'),
        ('documents', '0001_initial'),
    ]
    operations = [
        migrations.CreateModel(name='Invoice', fields=[
            ('id', models.BigAutoField(primary_key=True,serialize=False,auto_created=True,verbose_name='ID')),
            ('number', models.CharField(max_length=35,unique=True)),
            ('status', models.CharField(max_length=20,default='draft',choices=[('draft','Draft'),('issued','Issued'),('partially_paid','Partially paid'),('paid','Paid'),('void','Void')])),
            ('amount',models.DecimalField(max_digits=14,decimal_places=2,validators=[MinValueValidator(Decimal('0.00'))])),
            ('source_approved_at',models.DateTimeField()),
            ('created_at',models.DateTimeField(auto_now_add=True)),
            ('updated_at',models.DateTimeField(auto_now=True)),
            ('client',models.ForeignKey(to='clients.client',on_delete=django.db.models.deletion.PROTECT,related_name='invoices')),
            ('property',models.ForeignKey(to='clients.property',on_delete=django.db.models.deletion.PROTECT,related_name='invoices')),
            ('source_estimate',models.OneToOneField(to='estimates.estimate',on_delete=django.db.models.deletion.PROTECT,related_name='converted_invoice')),
            ('approved_pdf',models.ForeignKey(to='documents.estimatedocument',on_delete=django.db.models.deletion.PROTECT,related_name='invoices_from_approval')),
        ], options={'ordering':['-created_at']}),
    ]
