import uuid
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial=True
    dependencies=[migrations.swappable_dependency(settings.AUTH_USER_MODEL),('clients','0001_initial')]
    operations=[migrations.CreateModel(name='ReviewRequest', fields=[
        ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
        ('request_key',models.UUIDField(default=uuid.uuid4,editable=False,unique=True)),
        ('recipient',models.EmailField(max_length=254)),('subject',models.CharField(max_length=180)),
        ('status',models.CharField(choices=[('sending','Sending'),('sent','Sent'),('failed','Failed')],default='sending',max_length=12)),
        ('photo_count',models.PositiveSmallIntegerField(default=0)),('created_at',models.DateTimeField(auto_now_add=True)),('sent_at',models.DateTimeField(blank=True,null=True)),
        ('client',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='review_requests',to='clients.client')),
        ('sender',models.ForeignKey(null=True,on_delete=django.db.models.deletion.SET_NULL,to=settings.AUTH_USER_MODEL)),
    ],options={'ordering':['-created_at']})]
