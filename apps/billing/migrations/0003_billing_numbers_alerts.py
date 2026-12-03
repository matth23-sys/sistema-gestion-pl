"""Annual Billing identifiers and persistent overdue alerts; existing ledger is untouched."""
from django.db import migrations, models
import django.db.models.deletion
from django.utils import timezone


def assign_historical_billing_numbers(apps, schema_editor):
    Billing = apps.get_model('billing', 'BillingAccount')
    Counter = apps.get_model('billing', 'BillingYearSequence')
    alias = schema_editor.connection.alias
    counters = {}
    # Every old account gets a stable reference based on its original creation year.
    for obj in Billing.objects.using(alias).all().order_by('created_at', 'pk'):
        year = timezone.localtime(obj.created_at).year if obj.created_at else timezone.localdate().year
        count = counters.get(year, 0) + 1
        number = f'BILL-{year}-{count:05d}'
        while Billing.objects.using(alias).filter(number=number).exists():
            count += 1
            number = f'BILL-{year}-{count:05d}'
        Billing.objects.using(alias).filter(pk=obj.pk).update(number=number)
        counters[year] = count
    Counter.objects.using(alias).bulk_create([
        Counter(year=y, last_value=n) for y, n in counters.items()
    ])


def backfill_link_validity(apps, schema_editor):
    from datetime import timedelta
    Billing = apps.get_model('billing', 'BillingAccount')
    Installment = apps.get_model('billing', 'BillingInstallment')
    Contract = apps.get_model('contracts', 'Contract')
    alias = schema_editor.connection.alias
    for account in Billing.objects.using(alias).all().iterator():
        contract = Contract.objects.using(alias).get(pk=account.contract_id)
        final = Installment.objects.using(alias).filter(account_id=account.pk,kind='final').first()
        if not final:
            continue
        deadline = final.due_date + timedelta(days=90)
        Billing.objects.using(alias).filter(pk=account.pk).update(
            link_expires_on=max(deadline,contract.expires_on or deadline))


class Migration(migrations.Migration):
    # PostgreSQL must finish the data-update trigger checks before Django
    # creates the unique index on BillingAccount.number.
    # Keep each data backfill transactional with RunPython(atomic=True).
    atomic = False

    dependencies = [('billing', '0002_align_model_state'), ('contracts', '0005_contract_year_sequence')]
    operations = [
        migrations.CreateModel(name='BillingYearSequence',fields=[
            ('year',models.PositiveSmallIntegerField(primary_key=True,serialize=False)),
            ('last_value',models.PositiveIntegerField(default=0)),
        ]),
        migrations.AddField(model_name='billingaccount',name='number',
            field=models.CharField(max_length=22,null=True,blank=True,editable=False,unique=True)),
        migrations.RunPython(assign_historical_billing_numbers,migrations.RunPython.noop, atomic=True),
        migrations.AlterField(model_name='billingaccount',name='number',
            field=models.CharField(max_length=22,editable=False,unique=True)),
        migrations.AddField(model_name='billingaccount',name='link_expires_on',
            field=models.DateField(null=True,blank=True,help_text='Portal link lifetime; remains separate from the Contract signature offer expiration.')),
        migrations.RunPython(backfill_link_validity, migrations.RunPython.noop, atomic=True),
        migrations.CreateModel(name='BillingOverdueAlert',fields=[
            ('id',models.BigAutoField(auto_created=True,primary_key=True,serialize=False,verbose_name='ID')),
            ('first_seen_at',models.DateTimeField(auto_now_add=True)),
            ('last_seen_at',models.DateTimeField(auto_now=True)),
            ('resolved_at',models.DateTimeField(null=True,blank=True)),
            ('installment',models.OneToOneField(to='billing.billinginstallment',related_name='overdue_alert',on_delete=django.db.models.deletion.PROTECT)),
        ]),
    ]
