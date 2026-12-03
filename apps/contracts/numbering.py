"""Allocate immutable CTR-YYYY-NNNNN contract references atomically."""
from django.db import transaction
from django.utils import timezone
from .models import ContractYearSequence, Contract


def allocate_contract_number():
    year = timezone.localdate().year
    with transaction.atomic():
        row, _ = ContractYearSequence.objects.get_or_create(
            year=year, defaults={'last_value': 0})
        row = ContractYearSequence.objects.select_for_update().get(year=year)
        # Keep pre-existing formatted references safe when upgrading or importing.
        while True:
            row.last_value += 1
            number = f'CTR-{year}-{row.last_value:05d}'
            if not Contract.objects.filter(number=number).exists():
                row.save(update_fields=['last_value'])
                return number
