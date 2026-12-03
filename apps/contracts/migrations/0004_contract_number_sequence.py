from django.db import migrations, models


def initialize_sequence(apps, schema_editor):
    Contract = apps.get_model('contracts', 'Contract')
    Seq = apps.get_model('contracts', 'ContractNumberSequence')
    maximum = 0
    for number in Contract.objects.using(schema_editor.connection.alias).values_list('number', flat=True).iterator():
        if number and number.isascii() and number.isdecimal() and len(number) <= 18:
            maximum = max(maximum, int(number))
    Seq.objects.using(schema_editor.connection.alias).create(pk=1, last_value=maximum)


class Migration(migrations.Migration):
    dependencies = [('contracts', '0003_total_override')]
    operations = [
        migrations.CreateModel(name='ContractNumberSequence', fields=[
            ('id', models.BigAutoField(auto_created=True, primary_key=True, serialize=False, verbose_name='ID')),
            ('last_value', models.PositiveBigIntegerField(default=0)),
        ]),
        migrations.RunPython(initialize_sequence, migrations.RunPython.noop),
    ]
