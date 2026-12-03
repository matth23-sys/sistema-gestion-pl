"""Document quote arithmetic. A surcharge quotation is not Stripe authorization.

CT forbids payment-method surcharges; for NY/NJ a quoted 3% is an
UPPER LIMIT only. Checkout must verify actual merchant costs, card type,
network rules and required disclosures before charging any surcharge.
"""
from decimal import Decimal, ROUND_HALF_UP

ZERO = Decimal('0.00')
THREE = Decimal('3.00')


def money(value):
    return Decimal(str(value if value is not None else ZERO)).quantize(Decimal('0.01'), rounding=ROUND_HALF_UP)


def surcharge(base, payment_method, state, percent=THREE):
    if payment_method != 'card' or (state or '').upper() == 'CT':
        return ZERO
    percent = Decimal(str(percent or ZERO))
    if not ZERO <= percent <= THREE:
        raise ValueError('The quoted card rate must be between 0% and 3%.')
    return money(money(base) * percent / 100)


def quote(subtotal, discount_percent, tax_percent, payment_method, state, card_percent=ZERO):
    sub = money(subtotal)
    discount = money(sub * Decimal(str(discount_percent or ZERO)) / 100)
    taxed_base = max(ZERO, sub - discount)
    tax = money(taxed_base * Decimal(str(tax_percent or ZERO)) / 100)
    base = money(taxed_base + tax)
    fee = surcharge(base, payment_method, state, card_percent)
    return {'subtotal': sub, 'discount': discount, 'tax': tax,
            'base': base, 'card_fee': fee, 'total': money(base + fee)}
