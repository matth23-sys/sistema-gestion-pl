from decimal import Decimal, ROUND_HALF_UP
from django.db import migrations, models
from django.core.validators import MinValueValidator, MaxValueValidator


def convert_fixed_discount_to_percent(apps, schema_editor):
    Estimate = apps.get_model('estimates', 'Estimate')
    EstimateLine = apps.get_model('estimates', 'EstimateLine')
    database = schema_editor.connection.alias
    for estimate in Estimate.objects.using(database).all().iterator():
        amount = estimate.discount or Decimal('0')
        if not amount:
            continue
        subtotal = sum((line.quantity * line.unit_price for line in EstimateLine.objects.using(database).filter(estimate_id=estimate.pk)), Decimal('0'))
        if subtotal > 0:
            rate = min(Decimal('100'), (amount * Decimal('100') / subtotal)).quantize(Decimal('0.001'), rounding=ROUND_HALF_UP)
        else:
            rate = Decimal('0')
        Estimate.objects.using(database).filter(pk=estimate.pk).update(discount=rate)


class Migration(migrations.Migration):
    dependencies = [('estimates', '0002_estimateline_notes')]
    operations = [
        migrations.RunPython(convert_fixed_discount_to_percent, migrations.RunPython.noop),
        migrations.RenameField(model_name='estimate', old_name='discount', new_name='discount_percent'),
        migrations.AlterField(model_name='estimate', name='discount_percent',
            field=models.DecimalField(decimal_places=3, default=Decimal('0.00'), max_digits=6,
                validators=[MinValueValidator(Decimal('0.00')), MaxValueValidator(Decimal('100'))])),
    ]
