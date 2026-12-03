from decimal import Decimal
from django.db import migrations, models
import django.db.models.deletion
from django.core.validators import MinValueValidator

class Migration(migrations.Migration):
    dependencies = [('invoices', '0001_initial')]
    operations = [
        migrations.AlterField(model_name='invoice', name='source_estimate', field=models.OneToOneField(to='estimates.estimate', on_delete=django.db.models.deletion.PROTECT, related_name='converted_invoice', null=True, blank=True)),
        migrations.AlterField(model_name='invoice', name='approved_pdf', field=models.ForeignKey(to='documents.estimatedocument', on_delete=django.db.models.deletion.PROTECT, related_name='invoices_from_approval', null=True, blank=True)),
        migrations.AlterField(model_name='invoice', name='source_approved_at', field=models.DateTimeField(null=True, blank=True)),
        migrations.AddField(model_name='invoice', name='title', field=models.CharField(max_length=200, blank=True)),
        migrations.AddField(model_name='invoice', name='scope', field=models.TextField(blank=True)),
        migrations.AddField(model_name='invoice', name='discount_amount', field=models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
        migrations.AddField(model_name='invoice', name='tax_amount', field=models.DecimalField(max_digits=14,decimal_places=2,default=Decimal('0.00'))),
        migrations.AddField(model_name='invoice', name='payment_method', field=models.CharField(max_length=20, choices=[('cash','Cash'),('check','Check'),('card','Card'),('financed','Financed'),('other','Other')], default='check')),
        migrations.CreateModel(name='InvoiceLine', fields=[
            ('id', models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('kind',models.CharField(max_length=10,choices=[('item','Item / Labor'),('material','Material')],default='item')),
            ('description',models.CharField(max_length=300)),('notes',models.TextField(blank=True)),
            ('quantity',models.DecimalField(max_digits=12,decimal_places=2,default=Decimal('1.00'),validators=[MinValueValidator(Decimal('0.01'))])),
            ('unit',models.CharField(max_length=30,default='each')),
            ('unit_price',models.DecimalField(max_digits=12,decimal_places=2,default=Decimal('0.00'),validators=[MinValueValidator(Decimal('0.00'))])),
            ('sort_order',models.PositiveSmallIntegerField(default=0)),
            ('invoice',models.ForeignKey(to='invoices.invoice',related_name='lines',on_delete=django.db.models.deletion.CASCADE)),
        ], options={'ordering':['kind','sort_order','pk']}),
    ]
