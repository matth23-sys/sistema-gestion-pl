from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial=True
    dependencies=[migrations.swappable_dependency(settings.AUTH_USER_MODEL)]
    operations=[
        migrations.CreateModel(name='Client',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('first_name',models.CharField(max_length=100)),('last_name',models.CharField(max_length=100)),('customer_type',models.CharField(choices=[('residential','Residential'),('commercial','Commercial')],default='residential',max_length=15)),('company_name',models.CharField(blank=True,max_length=180)),('email',models.EmailField(blank=True,max_length=254)),('phone',models.CharField(blank=True,max_length=40)),('preferred_contact',models.CharField(choices=[('email','Email'),('phone','Phone'),('sms','SMS')],default='email',max_length=15)),('notes',models.TextField(blank=True)),('is_active',models.BooleanField(default=True)),('created_at',models.DateTimeField(auto_now_add=True)),('updated_at',models.DateTimeField(auto_now=True)),('created_by',models.ForeignKey(null=True,on_delete=django.db.models.deletion.SET_NULL,related_name='created_clients',to=settings.AUTH_USER_MODEL))],options={'ordering':['-created_at']}),
        migrations.CreateModel(name='Property',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('label',models.CharField(blank=True,max_length=120)),('address',models.CharField(max_length=250)),('address_2',models.CharField(blank=True,max_length=150)),('city',models.CharField(max_length=100)),('state',models.CharField(choices=[('NY','New York'),('NJ','New Jersey'),('CT','Connecticut')],max_length=2)),('zip_code',models.CharField(max_length=15)),('notes',models.TextField(blank=True)),('is_primary',models.BooleanField(default=False)),('created_at',models.DateTimeField(auto_now_add=True)),('client',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='properties',to='clients.client'))])
    ]
