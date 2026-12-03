"""Contract-independent annual sequential BILL-YYYY-NNNNN numbers."""
from django.db import transaction
from django.utils import timezone
from .models import BillingYearSequence, BillingAccount


def allocate_billing_number():
    year = timezone.localdate().year
    with transaction.atomic():
        row, _ = BillingYearSequence.objects.get_or_create(year=year, defaults={'last_value': 0})
        row = BillingYearSequence.objects.select_for_update().get(year=year)
        while True:
            row.last_value += 1
            number = f'BILL-{year}-{row.last_value:05d}'
            if not BillingAccount.objects.filter(number=number).exists():
                row.save(update_fields=['last_value'])
                return number
