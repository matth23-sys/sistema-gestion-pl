"""Atomic, yearly ETM numbering. Legacy PLG- numbers remain unchanged."""
from django.db import transaction
from django.utils import timezone
from .models import Estimate, EstimateSequence


def next_estimate_number():
    year = timezone.localdate().year
    prefix = f'ETM-{year}-'
    with transaction.atomic():
        counter, _ = EstimateSequence.objects.get_or_create(year=year, defaults={'last_number': 0})
        counter = EstimateSequence.objects.select_for_update().get(pk=counter.pk)
        if not counter.last_number:
            # Handles already-created ETM records if a sequence row was restored.
            for number in Estimate.objects.filter(number__startswith=prefix).values_list('number', flat=True):
                suffix = number[len(prefix):]
                if suffix.isdecimal():
                    counter.last_number = max(counter.last_number, int(suffix))
        counter.last_number += 1
        counter.save(update_fields=['last_number'])
        return f'{prefix}{counter.last_number:05d}'
