from django.db import migrations, models
class Migration(migrations.Migration):
    dependencies=[('contracts','0002_master_agreement')]
    operations=[migrations.AddField(model_name='contract',name='total_override',field=models.DecimalField(max_digits=14,decimal_places=2,null=True,blank=True,help_text='Optional final contract amount; overrides calculated total without changing the source Invoice.'))]
