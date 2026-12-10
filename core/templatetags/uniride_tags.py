"""Custom template tags and filters for UniRide internationalisation and accessibility."""

from django import template
from django.utils import timezone

register = template.Library()


@register.filter
def rs_seat(value):
    """Format whole PKR amount with '/ seat' consistently (SRS 3.1, 4.6.3, 6.3)."""
    if value is None or value == '':
        return ''
    try:
        amount = int(value)
        return f'Rs. {amount:,} / seat'
    except (TypeError, ValueError):
        return f'Rs. {value} / seat'


@register.filter
def rs_total(value):
    """Format whole PKR total amount (SRS 6.3)."""
    if value is None or value == '':
        return ''
    try:
        amount = int(value)
        return f'Rs. {amount:,}'
    except (TypeError, ValueError):
        return f'Rs. {value}'


@register.filter
def pkt_datetime(value):
    """Format datetime as 'DD Mon YYYY, hh:mm AM/PM PKT' (SRS 6.3)."""
    if not value:
        return ''
    local_dt = timezone.localtime(value)
    return f"{local_dt.strftime('%d %b %Y, %I:%M %p')} PKT"


@register.filter
def pkt_date(value):
    """Format date as 'DD Mon YYYY' (SRS 6.3)."""
    if not value:
        return ''
    local_dt = timezone.localtime(value)
    return local_dt.strftime('%d %b %Y')


@register.filter
def pkt_time(value):
    """Format time as 'hh:mm AM/PM PKT' (SRS 6.3)."""
    if not value:
        return ''
    local_dt = timezone.localtime(value)
    return f"{local_dt.strftime('%I:%M %p')} PKT"


@register.filter
def booking_badge_class(status):
    mapping = {
        'PENDING': 'bg-warning-subtle text-warning-emphasis border border-warning-subtle',
        'CONFIRMED': 'bg-success-subtle text-success-emphasis border border-success-subtle',
        'REJECTED': 'bg-danger-subtle text-danger-emphasis border border-danger-subtle',
        'CANCELLED': 'bg-secondary-subtle text-secondary-emphasis border border-secondary-subtle',
    }
    return mapping.get(status, 'bg-secondary-subtle text-secondary-emphasis')


@register.filter
def ride_badge_class(status):
    mapping = {
        'ACTIVE': 'bg-success-subtle text-success-emphasis border border-success-subtle',
        'FULL': 'bg-info-subtle text-info-emphasis border border-info-subtle',
        'CANCELLED': 'bg-danger-subtle text-danger-emphasis border border-danger-subtle',
        'COMPLETED': 'bg-secondary-subtle text-secondary-emphasis border border-secondary-subtle',
    }
    return mapping.get(status, 'bg-secondary-subtle text-secondary-emphasis')
