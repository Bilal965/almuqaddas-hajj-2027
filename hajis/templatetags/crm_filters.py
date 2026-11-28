"""Template filters for Indian numbering system INR formatting and status styling."""
from decimal import Decimal, InvalidOperation
from django import template

register = template.Library()


def format_indian_currency(value, include_symbol=True):
    """Format a numeric/Decimal value using Indian numbering system (e.g., ₹5,75,000)."""
    if value is None or value == '':
        return '₹0' if include_symbol else '0'
    try:
        dec = Decimal(str(value)).quantize(Decimal('0.01'))
    except (InvalidOperation, ValueError, TypeError):
        return str(value)

    negative = dec < 0
    dec = abs(dec)

    # Split integer and fractional part
    int_part, dec_part = f'{dec:.2f}'.split('.')
    if len(int_part) > 3:
        last_three = int_part[-3:]
        remaining = int_part[:-3]
        groups = []
        while len(remaining) > 2:
            groups.append(remaining[-2:])
            remaining = remaining[:-2]
        if remaining:
            groups.append(remaining)
        groups.reverse()
        formatted_int = ','.join(groups) + ',' + last_three
    else:
        formatted_int = int_part

    if dec_part != '00':
        result = f'{formatted_int}.{dec_part}'
    else:
        result = formatted_int

    prefix = '-₹' if (negative and include_symbol) else ('₹' if include_symbol else ('-' if negative else ''))
    return f'{prefix}{result}'


@register.filter(name='inr')
def inr_filter(value):
    return format_indian_currency(value, include_symbol=True)


@register.filter(name='inr_plain')
def inr_plain_filter(value):
    return format_indian_currency(value, include_symbol=False)


@register.filter(name='filesize_kb')
def filesize_kb(value):
    try:
        size = int(value or 0)
    except (ValueError, TypeError):
        return '0 KB'
    if size >= 1024 * 1024:
        return f'{size / (1024 * 1024):.1f} MB'
    return f'{max(1, size // 1024)} KB'
