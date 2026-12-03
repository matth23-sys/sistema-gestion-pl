import apps.documents.models
import apps.documents.storage
from django.conf import settings
from django.db import migrations, models
import django.db.models.deletion

class Migration(migrations.Migration):
    initial=True
    dependencies=[migrations.swappable_dependency(settings.AUTH_USER_MODEL),('estimates','0001_initial')]
    operations=[migrations.CreateModel(name='EstimateDocument',fields=[('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),('kind',models.CharField(choices=[('pdf','Estimate PDF'),('photo','Work photo'),('attachment','Attachment')],max_length=12)),('file',models.FileField(storage=apps.documents.storage.DocumentStorage(),upload_to=apps.documents.models.document_path)),('original_name',models.CharField(max_length=255)),('version',models.PositiveIntegerField(default=1)),('created_at',models.DateTimeField(auto_now_add=True)),('estimate',models.ForeignKey(on_delete=django.db.models.deletion.PROTECT,related_name='documents',to='estimates.estimate')),('uploaded_by',models.ForeignKey(null=True,on_delete=django.db.models.deletion.SET_NULL,to=settings.AUTH_USER_MODEL))],options={'ordering':['-created_at']}),migrations.AddConstraint(model_name='estimatedocument',constraint=models.UniqueConstraint(condition=models.Q(('kind','pdf')),fields=('estimate','kind','version'),name='unique_estimate_pdf_version'))]
