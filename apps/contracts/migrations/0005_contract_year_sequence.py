"""Add new annual numbering, keeping previous contract references immutable."""
import re
from django.db import migrations, models


def seed_years(apps, schema_editor):
    Contract = apps.get_model('contracts', 'Contract')
    Sequence = apps.get_model('contracts', 'ContractYearSequence')
    alias = schema_editor.connection.alias
    years = {}
    for number in Contract.objects.using(alias).values_list('number', flat=True).iterator():
        match = re.fullmatch(r'CTR-(\d{4})-(\d{5,})', number or '')
        if match:
            year, seq = map(int, match.groups())
            years[year] = max(seq, years.get(year, 0))
    Sequence.objects.using(alias).bulk_create([
        Sequence(year=year, last_value=seq) for year, seq in years.items()
    ])


class Migration(migrations.Migration):
    dependencies = [('contracts', '0004_contract_number_sequence')]
    operations = [
        migrations.CreateModel(name='ContractYearSequence', fields=[
            ('year', models.PositiveSmallIntegerField(primary_key=True, serialize=False)),
            ('last_value', models.PositiveIntegerField(default=0)),
        ]),
        migrations.RunPython(seed_years, migrations.RunPython.noop),
    ]
