from decimal import Decimal
from django.db import migrations, models
from django.core.validators import MinValueValidator, MaxValueValidator


class Migration(migrations.Migration):
    dependencies = [('estimates', '0004_estimate_review_link')]
    operations = [
        migrations.AddField(model_name='estimate', name='card_surcharge_percent', field=models.DecimalField(max_digits=5, decimal_places=2, default=Decimal('0.00'), validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('3.00'))])),
        migrations.CreateModel(name='EstimateSequence', fields=[('id', models.BigAutoField(primary_key=True, serialize=False)), ('year', models.PositiveSmallIntegerField(unique=True)), ('last_number', models.PositiveIntegerField(default=0))]),
    ]
