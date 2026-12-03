from django.db import migrations, models


class Migration(migrations.Migration):
    dependencies = [('estimates', '0001_initial')]

    operations = [
        migrations.AddField(
            model_name='estimateline',
            name='notes',
            field=models.TextField(blank=True, help_text='Scope details, tasks or exclusions for this line'),
        ),
    ]
