"""Contract total calculation: single source for editor, conversion and PDF."""
from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal('0.00')


def money(value):
    return Decimal(value if value is not None else ZERO).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


TEST_CARD_NOTICE = ("A 3% card processing surcharge is included above. The TOTAL CHARGED amount is the amount that will be "
                    "processed securely through Stripe.")


def test_card_surcharge_enabled():
    # Sandbox only. Never enable this via the live payment configuration.
    from django.conf import settings
    from apps.settings_app.models import PaymentConfiguration
    if not settings.DEBUG:
        return False
    cfg = PaymentConfiguration.objects.order_by('pk').first()
    return bool(cfg and cfg.stripe_enabled and cfg.stripe_mode == 'test')


def price_breakdown(subtotal, discount, tax, override, payment_method, state=None, *, test_surcharge=False):
    original = money(subtotal) - money(discount) + money(tax)
    base = money(override) if override is not None else max(ZERO, original)
    fee = money(max(ZERO, money(subtotal)) * Decimal('0.03')) if (
        test_surcharge and payment_method == 'card' and state in ('NY', 'NJ') and base > ZERO
    ) else ZERO
    return {'original': money(original), 'base': base, 'card_fee': fee, 'total': base + fee}


def has_test_card_surcharge(contract):
    """Only contracts explicitly saved by the sandbox workflow qualify."""
    if contract.card_fee_notice != TEST_CARD_NOTICE:
        return False
    price = price_breakdown(contract.subtotal, contract.discount_amount, contract.tax_amount,
        contract.total_override, contract.payment_method, contract.property.state, test_surcharge=True)
    return price['card_fee'] > ZERO and price['total'] == contract.total


def billing_input_errors(total, deposit, completion_date, *, earliest_date, start_date=None):
    """Validate the financial inputs before a Contract becomes a receivable."""
    errors = {}
    total, deposit = money(total), money(deposit)
    if total <= ZERO:
        errors['deposit_amount'] = 'Contract total must be greater than zero.'
    elif deposit <= ZERO:
        errors['deposit_amount'] = 'Initial deposit must be greater than zero.'
    elif deposit > total:
        errors['deposit_amount'] = f'Initial deposit cannot exceed the contract total (${total:.2f}).'
    if not completion_date:
        errors['completion_date'] = 'Estimated completion date is required for the final payment.'
    elif completion_date < earliest_date or (start_date and completion_date < start_date):
        errors['completion_date'] = 'Estimated completion date cannot precede the payment or project start date.'
    return errors
