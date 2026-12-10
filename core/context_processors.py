"""
Template context processors exposing unread notification counts, unread messages, and SRS config constants.
"""

from django.conf import settings
from django.db.models import Q

from core.models import Message, Notification


def uniride_globals(request):
    """Inject navigation badge counts and global UI settings."""
    unread_notifications_count = 0
    unread_messages_count = 0

    if request.user.is_authenticated and request.user.is_active:
        unread_notifications_count = Notification.objects.filter(
            user=request.user,
            is_read=False,
        ).count()
        unread_messages_count = (
            Message.objects.filter(read_at__isnull=True)
            .filter(
                Q(recipient=request.user)
                | (Q(is_broadcast=True) & Q(thread_traveler=request.user) & ~Q(sender=request.user))
            )
            .count()
        )

    return {
        'unread_notifications_count': unread_notifications_count,
        'unread_messages_count': unread_messages_count,
        'UNIRIDE_POLL_INTERVAL_SECONDS': getattr(settings, 'UNIRIDE_POLL_INTERVAL_SECONDS', 30),
        'UNIRIDE_MAX_SEATS_CAPACITY': getattr(settings, 'UNIRIDE_MAX_SEATS_CAPACITY', 60),
        'UNIRIDE_MAX_SEATS_PER_BOOKING': getattr(settings, 'UNIRIDE_MAX_SEATS_PER_BOOKING', 6),
        'UNIRIDE_CANCELLATION_CUTOFF_HOURS': getattr(settings, 'UNIRIDE_CANCELLATION_CUTOFF_HOURS', 2),
        'EMAIL_VERIFICATION_ENABLED': getattr(settings, 'EMAIL_VERIFICATION_ENABLED', False),
    }
